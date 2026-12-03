"""Optional Chromium acceptance using the same loopback APIs as the operator."""

import json
import os
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from masf import cli, queue, worker
from masf.system import CommandTimeout
from tests.test_dashboard import JOB, TOKEN, create_fixture


@unittest.skipUnless(os.environ.get("MASF_DASHBOARD_BROWSER") == "1",
                     "requires local Playwright and Chromium")
class BrowserFixture(unittest.TestCase):
    local_actions = False
    read_only = False
    configuration = False

    def setUp(self):
        from playwright.sync_api import expect, sync_playwright

        self.expect = expect
        self.app = create_fixture(self, local=self.local_actions, read_only=self.read_only,
                                  configuration=self.configuration)
        self.origin = f"http://127.0.0.1:{self.app.port}"
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(executable_path=os.environ.get("MASF_DASHBOARD_CHROMIUM"))
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={"width": 1440, "height": 1000})
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def capture(self, name, *, full_page=True):
        folder = Path(os.environ.get("MASF_DASHBOARD_EVIDENCE", "/tmp/masf-dashboard-evidence"))
        folder.mkdir(parents=True, exist_ok=True)
        position = self.page.evaluate("[scrollX, scrollY]")
        if full_page:
            self.page.evaluate("window.scrollTo(0, 0)")
        self.page.screenshot(path=folder / f"{name}.png", full_page=full_page)
        if full_page:
            self.page.evaluate("([x, y]) => window.scrollTo(x, y)", position)
        self.assertEqual(self.errors, [])

    def dashboard(self, query=""):
        self.page.goto(self.origin + "/dashboard/" + query)
        self.expect(self.page.locator("#freshness")).to_contain_text("Última actualización")

    def refresh(self):
        self.page.get_by_role("button", name="Actualizar", exact=True).click()
        self.expect(self.page.locator("#main")).to_have_attribute("aria-busy", "false")

    def authenticate(self, token=TOKEN):
        self.page.get_by_label("Token del operador").fill(token)
        self.page.get_by_role("button", name="Consultar acciones").click()

    def decision(self, text):
        form = self.page.locator("#operator-actions fieldset")
        form.get_by_role("textbox").fill(text)
        form.get_by_role("checkbox").check()
        form.locator('button[type="submit"]').click()

    def head_conflict(self):
        app = self.app
        app.open_ci_pr()
        worker.command(["git", "branch", "-f", "masf/issue-1", app.base], cwd=app.source)
        app.prs[0]["head"]["sha"] = app.base
        queue.save(app.worker.db, app.ci_job(), "needs_input", retry="pr_open",
                   head_conflict={"expected": app.old_head, "observed": app.base},
                   reason="Head inesperado. Revisa y acepta el commit observado para continuar.")
        return app.old_head, app.base

    def applied(self, state):
        receipt = self.page.get_by_role("heading", name="Recibo de la decisión").locator("..")
        self.refresh()
        self.expect(receipt.get_by_text("Aplicada", exact=True)).to_be_visible()
        self.expect(receipt.get_by_text(state, exact=True).first).to_be_visible()

    def accepted(self):
        self.expect(self.page.get_by_text("Aceptada · pendiente de aplicación", exact=True)).to_be_visible()

    def retry_after_lost_response(self, text):
        idempotency_keys = []

        def lose_first_response(route):
            if route.request.method != "POST":
                route.continue_()
                return
            idempotency_keys.append(route.request.headers["idempotency-key"])
            if len(idempotency_keys) == 1:
                route.fetch()
                route.abort()
            else:
                route.continue_()

        self.page.route("**/actions", lose_first_response)
        self.decision(text)
        self.page.get_by_role("button", name="Reintentar el mismo envío").click()
        self.accepted()
        self.assertEqual(len(idempotency_keys), 2)
        self.assertEqual(idempotency_keys[0], idempotency_keys[1])
        self.page.unroute("**/actions", lose_first_response)


class LocalDashboardBrowser(BrowserFixture):
    local_actions = True

    def test_accept_head_button_reviews_submits_and_applies_the_observed_commit(self):
        previous, observed = self.head_conflict()
        app = self.app
        sent = []
        self.page.on("request", lambda request: sent.append(request) if request.method == "POST" else None)
        self.dashboard("?job=123/1")
        self.capture("39-intervencion-accion-resumen-1440")
        self.page.get_by_role("button", name="Aceptar head", exact=True).click()
        self.expect(self.page.get_by_role("tab", name="Intervención", exact=True)).to_have_attribute("aria-selected", "true")
        form = self.page.locator("#operator-actions form")
        self.expect(form.get_by_role("button", name="Aceptar head", exact=True)).to_be_visible()
        self.expect(self.page.locator("#intervention")).to_contain_text(previous)
        self.expect(self.page.locator("#intervention")).to_contain_text(observed)
        self.expect(self.page.get_by_role("link", name="Comparar head anterior y observado", exact=True)).to_have_attribute(
            "href", f"https://github.com/{app.job['slug']}/compare/{previous}...{observed}")
        self.assertEqual(sent, [])
        form.get_by_label("Motivo o evidencia").fill("He revisado los cambios del head observado")
        form.get_by_role("button", name="Aceptar head", exact=True).click()
        self.assertEqual(sent, [])
        form.get_by_role("checkbox").check()
        self.capture("37-aceptar-head-revision-1440")
        form.get_by_role("button", name="Aceptar head", exact=True).click()
        self.accepted()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].post_data_json["kind"], "accept_head")
        self.assertEqual(sent[0].post_data_json["options"], {"sha": observed})
        self.assertEqual(app.apply_pending(), 0)
        self.applied("PR abierto")
        current = app.ci_job()
        self.assertEqual((current["state"], current["candidate"], current["published_head"]),
                         ("pr_open", observed, observed))
        self.assertIsNone(current["head_conflict"])
        self.assertEqual(current["checks"], {})
        self.assertEqual(current["review"], {})
        self.assertEqual([item["kind"] for item in current["decisions"]], ["head"])
        self.capture("38-aceptar-head-aplicado-1440")

    def test_accept_head_rejects_a_commit_that_changes_after_review(self):
        previous, observed = self.head_conflict()
        app = self.app
        self.dashboard("?job=123/1")
        self.page.get_by_role("button", name="Aceptar head", exact=True).click()
        form = self.page.locator("#operator-actions form")
        form.get_by_label("Motivo o evidencia").fill("Revisión del commit observado")
        form.get_by_role("checkbox").check()
        worker.command(["git", "branch", "-f", "masf/issue-1", previous], cwd=app.source)
        app.prs[0]["head"]["sha"] = previous
        form.get_by_role("button", name="Aceptar head", exact=True).click()
        self.expect(self.page.get_by_text("Cambió el estado o la procedencia del PR. Revisa el contexto.", exact=True)).to_be_visible()
        self.assertEqual(app.ci_job()["published_head"], previous)
        self.assertNotEqual(app.ci_job()["published_head"], observed)
        self.assertEqual(app.worker.db.execute("SELECT count(*) FROM pending_actions").fetchone()[0], 0)

    def test_local_intervention_without_token(self):
        app = self.app
        app.scenario()
        self.assertEqual(app.run_ready(), 0)
        received = []

        def record_action(request):
            if "/actions" in request.url:
                received.append(request)

        self.page.on("request", record_action)
        self.dashboard("?job=" + JOB.removeprefix("/v1/jobs/") + "#intervention")
        self.expect(self.page.get_by_label("Respuesta", exact=True)).to_be_visible()
        self.expect(self.page.locator('#operator-actions button[type="submit"]')).to_have_text("Responder pregunta")
        self.expect(self.page.get_by_label("Token del operador")).to_have_count(0)
        self.expect(self.page.get_by_role("button", name="Consultar acciones")).to_have_count(0)
        self.retry_after_lost_response("Para Ana")
        self.assertEqual(app.apply_pending(), 0)
        self.applied("Planificación")
        self.expect(self.page.get_by_text("Local sin autenticación", exact=True).first).to_be_visible()
        self.assertTrue(any(request.method == "POST" for request in received))
        self.assertTrue(all("authorization" not in request.all_headers() for request in received))
        self.capture("15-intervencion-local")


class ReadOnlyDashboardBrowser(BrowserFixture):
    read_only = True

    def test_readonly_head_conflict_does_not_offer_an_execution_button(self):
        self.head_conflict()
        self.dashboard()
        self.expect(self.page.get_by_role("link", name="Aceptar head", exact=False)).to_have_count(0)
        self.dashboard("?job=123/1")
        self.expect(self.page.get_by_role("button", name="Aceptar head", exact=True)).to_have_count(0)
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        self.expect(self.page.get_by_text("Acciones deshabilitadas en este servicio.")).to_be_visible()
        self.expect(self.page.locator("#operator-actions form")).to_have_count(0)

    def test_observer_shows_evidence_without_offering_actions(self):
        self.app.scenario()
        self.assertEqual(self.app.run_ready(), 0)
        self.dashboard()
        card = self.page.locator(".job-card")
        self.expect(card.get_by_text("Solo observación")).to_be_visible()
        self.expect(card.get_by_role("link", name="Revisar intervención")).to_have_count(0)
        card.get_by_role("link", name="Ver evidencia").click()
        self.expect(self.page.get_by_role("heading", name="Cronología")).to_be_visible()
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        self.expect(self.page.get_by_text("Acciones deshabilitadas en este servicio.")).to_be_visible()
        self.expect(self.page.get_by_role("button", name="Enviar decisión")).to_have_count(0)
        self.capture("21-observacion")


class DashboardBrowser(BrowserFixture):
    def test_accept_head_button_requires_the_configured_authentication(self):
        self.head_conflict()
        self.dashboard()
        self.page.get_by_role("link", name="Aceptar head", exact=False).click()
        self.expect(self.page.get_by_label("Token del operador")).to_be_visible()
        self.expect(self.page.locator('#operator-actions button[type="submit"]')).to_have_text("Consultar acciones")
        self.authenticate()
        self.expect(self.page.locator('#operator-actions button[type="submit"]')).to_have_text("Aceptar head")

    def test_detail_tabs_show_one_panel_and_support_keyboard_history_and_deep_links(self):
        app = self.app
        app.open_ci_pr()
        app.snapshot_ci("completed", "success")
        self.dashboard("?job=123/1")
        tabs = self.page.get_by_role("tablist", name="Secciones del trabajo")
        overview = tabs.get_by_role("tab", name="Resumen", exact=True)
        checks = tabs.get_by_role("tab", name="Comprobaciones", exact=True)
        technical = tabs.get_by_role("tab", name="Datos técnicos", exact=True)
        self.expect(overview).to_have_attribute("aria-selected", "true")
        self.expect(self.page.get_by_role("tabpanel")).to_have_count(1)
        self.expect(self.page.locator("#verification")).not_to_be_visible()
        self.capture("35-tabs-resumen-1440")
        checks.click()
        self.expect(checks).to_have_attribute("aria-selected", "true")
        self.expect(self.page.locator("#verification")).to_be_visible()
        self.expect(self.page.locator("#overview")).not_to_be_visible()
        self.assertEqual(self.page.evaluate("scrollY"), 0)
        self.assertTrue(self.page.url.endswith("#verification"))
        self.expect(self.page.get_by_role("tabpanel")).to_have_attribute("aria-labelledby", checks.get_attribute("id"))
        self.expect(tabs.locator('[tabindex="0"]')).to_have_count(1)
        self.page.go_back()
        self.expect(overview).to_have_attribute("aria-selected", "true")
        self.page.go_forward()
        self.expect(checks).to_have_attribute("aria-selected", "true")
        checks.press("End")
        self.expect(technical).to_be_focused()
        self.expect(technical).to_have_attribute("aria-selected", "true")
        self.expect(self.page.locator("#technical > details")).to_have_attribute("open", "")
        self.page.go_back()
        self.expect(checks).to_have_attribute("aria-selected", "true")
        self.page.go_forward()
        self.expect(technical).to_have_attribute("aria-selected", "true")
        self.refresh()
        self.expect(technical).to_have_attribute("aria-selected", "true")
        technical.press("Home")
        self.expect(overview).to_be_focused()
        overview.press("ArrowLeft")
        self.expect(technical).to_be_focused()
        technical.press("ArrowRight")
        self.expect(overview).to_be_focused()
        overview.press("Tab")
        self.expect(self.page.get_by_role("tabpanel")).to_be_focused()
        self.expect(self.page.get_by_role("tabpanel")).to_have_count(1)
        self.page.set_viewport_size({"width": 390, "height": 844})
        checks.click()
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.capture("36-tabs-comprobaciones-390")
        attempt = app.worker.db.execute("SELECT id FROM stage_attempts ORDER BY rowid LIMIT 1").fetchone()[0]
        self.dashboard(f"?job=123/1#attempt-{attempt}")
        self.expect(tabs.get_by_role("tab", name="Intentos", exact=True)).to_have_attribute("aria-selected", "true")
        self.expect(self.page.locator(f"#attempt-{attempt}")).to_be_visible()
        event = app.worker.db.execute("SELECT min(id) FROM events").fetchone()[0]
        self.dashboard(f"?job=123/1#job-event-{event}")
        self.expect(tabs.get_by_role("tab", name="Cronología", exact=True)).to_have_attribute("aria-selected", "true")
        self.expect(self.page.locator(f"#job-event-{event}")).to_be_visible()
        for fragment in ("123", "unknown-section"):
            self.dashboard("?job=123/1#" + fragment)
            self.expect(overview).to_have_attribute("aria-selected", "true")

    def test_switching_tabs_preserves_intervention_draft_and_handles_removed_tab(self):
        app = self.app
        app.scenario()
        self.assertEqual(app.run_ready(), 0)
        self.dashboard("?job=123/1#intervention")
        self.authenticate()
        answer = self.page.get_by_label("Respuesta", exact=True)
        answer.fill("Para Ana, con un saludo breve")
        self.page.get_by_role("checkbox").check()
        self.page.get_by_role("tab", name="Resumen", exact=True).click()
        self.expect(answer).not_to_be_visible()
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        self.expect(answer).to_have_value("Para Ana, con un saludo breve")
        self.expect(self.page.get_by_role("checkbox")).to_be_checked()
        self.refresh()
        self.expect(answer).to_have_value("Para Ana, con un saludo breve")
        queue.save(app.worker.db, app.job, "cancelled")
        self.refresh()
        self.expect(self.page.get_by_role("tab", name="Intervención", exact=True)).to_have_count(0)
        self.expect(self.page.get_by_role("tab", name="Resumen", exact=True)).to_have_attribute("aria-selected", "true")
        self.expect(self.page.get_by_role("tabpanel")).to_have_count(1)

    def test_board_has_six_columns_with_ten_recent_jobs_and_progressive_expansion(self):
        app = self.app
        slug = app.job["slug"]
        states = ("building", "blocked", "checking", "pr_open", "queued", "merged")
        with app.worker.db:
            app.worker.db.execute("DELETE FROM jobs")
            for group, state in enumerate(states):
                for index in range(1, 24):
                    number = group * 100 + index
                    app.worker.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)", (
                        123, number, slug, state, json.dumps({"title": f"Trabajo {number}"})))
                    app.worker.db.execute(
                        "INSERT INTO events(repo_id,number,state,at,detail) VALUES(?,?,?,?,?)",
                        (123, number, state, f"2026-12-{24-index:02d} 10:00:00", "{}"))
        self.page.set_viewport_size({"width": 1920, "height": 1080})
        self.dashboard()
        lanes = self.page.locator(".board-lanes > .board-column")
        self.expect(lanes).to_have_count(6)
        self.assertGreaterEqual(self.page.locator("main").bounding_box()["width"], 1880)
        for index, lane in enumerate(lanes.all()):
            self.expect(lane.locator(".column-count")).to_have_text("23")
            self.expect(lane.locator(".job-card")).to_have_count(10)
            self.expect(lane.locator(".job-title").first).to_have_text(f"#{index*100+1} · Trabajo {index*100+1}")
            self.assertEqual(lane.bounding_box()["y"], lanes.first.bounding_box()["y"])
        done = self.page.get_by_role("region", name="Terminados", exact=True)
        more = done.get_by_role("button", name="Ver 10 más", exact=True)
        more.focus()
        self.page.keyboard.press("Enter")
        self.expect(done.locator(".job-card")).to_have_count(20)
        done.locator(".card-stack").evaluate("list => { list.scrollTop = 100; }")
        with app.worker.db:
            app.worker.db.execute("INSERT INTO events(repo_id,number,state,at,detail) VALUES(123,1,'building',?, '{}')",
                                  ("2026-12-24 10:00:00",))
        self.refresh()
        self.expect(done.locator(".job-card")).to_have_count(20)
        self.assertEqual(done.locator(".card-stack").evaluate("list => list.scrollTop"), 100)
        done.get_by_role("button", name="Ver 3 más", exact=True).click()
        self.expect(done.locator(".job-card")).to_have_count(23)
        done.get_by_role("button", name="Mostrar solo 10", exact=True).click()
        self.expect(done.locator(".job-card")).to_have_count(10)
        self.page.locator(".board .card-stack").evaluate_all("lists => lists.forEach(list => { list.scrollTop = 0; })")
        self.page.evaluate("window.scrollTo(0, 0)")
        self.capture("30-tablero-seis-columnas-1920", full_page=False)
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.capture("31-tablero-seis-columnas-movil", full_page=False)
        self.dashboard("?q=Trabajo+523")
        self.expect(done.locator(".job-title")).to_have_count(1)
        self.expect(done.locator(".job-title")).to_have_text("#523 · Trabajo 523")
        done.locator(".job-title").click()
        self.page.get_by_role("link", name="Volver al tablero").click()
        self.expect(done.locator(".job-title")).to_have_count(1)

    def test_job_detail_prioritizes_summary_and_keeps_technical_evidence_folded(self):
        app = self.app
        app.open_ci_pr()
        app.snapshot_ci("completed", "success")
        self.dashboard("?job=123/1")
        self.expect(self.page.locator(".detail-nav")).to_be_visible()
        self.expect(self.page.locator("#overview")).to_contain_text("PR abierto")
        self.expect(self.page.locator("#verification")).to_contain_text("Comprobación local correcta")
        self.expect(self.page.locator("#technical > details")).not_to_have_attribute("open", "")
        self.expect(self.page.locator("#attempt-history")).not_to_have_attribute("open", "")
        self.assertLess(self.page.locator("main").bounding_box()["height"], 1700)
        self.capture("32-detalle-resumen-1440")
        self.page.locator(".detail-nav").get_by_role("tab", name="Datos técnicos", exact=True).click()
        self.expect(self.page.locator("#technical > details")).to_have_attribute("open", "")
        self.refresh()
        self.expect(self.page.locator("#technical > details")).to_have_attribute("open", "")
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator(".detail-nav").get_by_role("tab", name="Resumen", exact=True).click()
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.capture("33-detalle-resumen-390", full_page=False)
        self.page.set_viewport_size({"width": 1440, "height": 1000})
        self.dashboard("?pull=123/3")
        self.expect(self.page.locator(".detail-nav")).to_be_visible()
        self.expect(self.page.locator("#pr-verification > details")).not_to_have_attribute("open", "")
        self.page.locator(".detail-nav").get_by_role("tab", name="Checks y política", exact=True).click()
        self.expect(self.page.locator("#pr-verification > details")).to_have_attribute("open", "")
        self.page.locator("#pr-verification > details > summary").click()
        self.capture("34-detalle-pr-1440")
        attempt = app.worker.db.execute("SELECT id FROM stage_attempts ORDER BY rowid LIMIT 1").fetchone()[0]
        self.dashboard(f"?job=123/1#attempt-{attempt}")
        self.expect(self.page.locator(f"#attempt-{attempt}")).to_be_visible()
        self.expect(self.page.locator("#attempt-history")).to_have_attribute("open", "")

    def test_external_links_open_a_new_tab_while_internal_navigation_stays_local(self):
        app = self.app
        app.open_ci_pr()
        app.snapshot_ci("completed", "failure")
        self.dashboard("?view=pulls")
        self.page.context.route("https://github.com/**", lambda route: route.fulfill(
            status=200, content_type="text/html", body="<title>GitHub de prueba</title>"))
        external = self.page.get_by_role("link", name="PR en GitHub", exact=True)
        self.expect(external).to_have_attribute("target", "_blank")
        source_url = self.page.url
        with self.page.expect_popup() as opened:
            external.click()
        popup = opened.value
        popup.wait_for_load_state()
        self.assertTrue(popup.url.startswith("https://github.com/"))
        self.assertTrue(popup.evaluate("window.opener === null"))
        self.assertEqual(self.page.url, source_url)
        popup.close()
        self.page.locator('.pull-list a[href*="pull="]').click()
        self.expect(self.page.get_by_role("heading", name="Estado de CI", exact=True)).to_be_visible()
        for path in ("", "?view=pulls", "?job=123/1", "?pull=123/3"):
            self.page.goto(self.origin + "/dashboard/" + path)
            self.expect(self.page.locator("#main")).to_have_attribute("aria-busy", "false")
            links = self.page.locator('a[href^="https://"]')
            self.assertGreater(links.count(), 0)
            for link in links.all():
                self.expect(link).to_have_attribute("target", "_blank")
                self.assertEqual(set(link.get_attribute("rel").split()), {"noopener", "noreferrer"})
            for link in self.page.locator('a[href^="/"], a[href^="#"]').all():
                self.assertIsNone(link.get_attribute("target"))

    def test_board_projects_the_complete_queue_and_preserves_filters(self):
        app = self.app
        columns = {
            "En curso": ("planning", "building", "retry_wait"),
            "Requiere atención": ("needs_input", "blocked"),
            "Verificación": ("checking", "reviewing"),
            "Integración": ("publishing", "pr_open", "merge_review"),
            "En cola": ("queued",),
            "Terminados": ("merged", "closed", "cancelled"),
        }
        titles = {
            "planning": "Preparar la migración del catálogo",
            "building": "Añadir búsqueda por etiqueta",
            "retry_wait": "Repetir la verificación del perfil",
            "needs_input": "Aclarar los campos de exportación",
            "blocked": "Actualizar los archivos protegidos",
            "checking": "Validar el índice de artículos",
            "reviewing": "Revisar el contrato de observación",
            "publishing": "Publicar la corrección del formulario",
            "pr_open": "Mostrar el estado de cada consulta",
            "merge_review": "Evaluar la integración del historial",
            "queued": "Documentar los filtros guardados",
            "merged": "Conservar el contexto del listado",
            "closed": "Retirar la opción duplicada",
            "cancelled": "Archivar la limpieza de prueba",
        }
        slug = app.job["slug"]
        rows = []
        number = 2
        for states in columns.values():
            for state in states:
                body = {"title": titles[state]}
                if state == "blocked":
                    body.update(reason="Revisar el alcance", retry="checking")
                if state == "retry_wait":
                    body["recovery_wait"] = {"until": 1893456000, "stage": "building"}
                if state in ("pr_open", "merge_review"):
                    body["pr_number"] = 20 + number
                rows.append((123, number, slug, state, json.dumps(body)))
                number += 1
        with app.worker.db:
            app.worker.db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?)", rows)
        self.dashboard()
        self.page.keyboard.press("Tab")
        self.expect(self.page.get_by_role("link", name="Saltar al contenido")).to_be_focused()
        self.assertEqual(self.page.evaluate("getComputedStyle(document.activeElement).outlineStyle"), "solid")
        lanes = self.page.locator(".board-lanes > .board-column")
        self.assertEqual(lanes.nth(0).bounding_box()["y"], lanes.nth(1).bounding_box()["y"])
        self.capture("17-tablero-1440")
        for selector in (".job-repo", ".job-title", ".badge.active", ".badge.blocked",
                         ".badge.verify", ".badge.integrate", ".badge.done"):
            contrast = self.page.locator(selector).first.evaluate(r"""item => {
                const luminance = color => {
                    const channels = color.match(/\d+/g).slice(0, 3).map(value => {
                        const channel = Number(value) / 255;
                        return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
                    });
                    return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2];
                };
                const foreground = luminance(getComputedStyle(item).color);
                let surface = item;
                while (getComputedStyle(surface).backgroundColor === "rgba(0, 0, 0, 0)") {
                    surface = surface.parentElement;
                }
                const background = luminance(getComputedStyle(surface).backgroundColor);
                return (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
            }""")
            self.assertGreaterEqual(contrast, 4.5, selector)
        self.page.evaluate("document.activeElement.blur()")
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.capture("18-tablero-390")
        self.page.set_viewport_size({"width": 1440, "height": 1000})
        other = "otro/" + "repositorio" * 7
        rows.clear()
        rows.extend((999, number, other, "closed", json.dumps({"title": "Trabajo archivado"}))
                    for number in range(1, 100))
        title = "Resultado posterior " + "título-largo-" * 12
        rows.append((999, 112, other, "building", json.dumps({"title": title, "candidate": "a" * 40})))
        with app.worker.db:
            app.worker.db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?)", rows)
        self.dashboard()
        board = self.page.locator(".board")
        done = board.get_by_role("region", name="Terminados", exact=True)
        while done.get_by_role("button", name="Ver ", exact=False).count():
            done.get_by_role("button", name="Ver ", exact=False).click()
        for column, states in columns.items():
            region = board.get_by_role("region", name=column, exact=True)
            for state in states:
                self.expect(region.locator(".job-title").filter(has_text=titles[state])).to_have_count(1)
            count = len(states) + {"En curso": 1, "En cola": 1, "Terminados": 99}.get(column, 0)
            self.expect(region.locator(".column-count")).to_have_text(str(count))
        self.expect(board.locator(".job-card")).to_have_count(len(rows) + 1 + sum(map(len, columns.values())))
        self.expect(board.get_by_text("Reintento automático", exact=True)).to_be_visible()
        self.expect(board.get_by_text("Revisar el alcance", exact=True)).to_be_visible()

        self.page.get_by_role("searchbox", name="Buscar trabajos").fill("resultado posterior")
        self.page.get_by_role("button", name="Filtrar").click()
        self.expect(board.locator(".job-card")).to_have_count(1)
        self.page.locator('select[name="repo"]').select_option(other)
        self.page.get_by_label("Estado").select_option("building")
        self.page.get_by_role("button", name="Filtrar").click()
        board_url = self.page.url
        self.expect(board.get_by_role("region", name="En curso").locator(".column-count")).to_have_text("1")
        self.page.get_by_role("link", name="Listado", exact=True).click()
        list_url = self.page.url
        self.expect(self.page.locator(".job-title")).to_have_count(1)
        self.page.get_by_role("link", name="#112 · " + title).click()
        self.expect(self.page.get_by_role("heading", name=title)).to_be_visible()
        self.page.get_by_role("link", name="Volver al listado").click()
        self.assertEqual(self.page.url, list_url)
        self.page.get_by_role("link", name="Tablero", exact=True).click()
        self.assertEqual(self.page.url, board_url)
        for search in ("#112", other):
            self.page.get_by_role("searchbox", name="Buscar trabajos").fill(search)
            self.page.get_by_role("button", name="Filtrar").click()
            self.expect(board.locator(".job-card")).to_have_count(1)

        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.capture("19-tablero-movil-titulo-largo")
        self.page.get_by_role("link", name="#112 · " + title).click()
        self.expect(self.page.get_by_role("heading", name=title)).to_be_visible()
        self.page.locator(".detail-nav").get_by_role("tab", name="Datos técnicos", exact=True).click()
        self.expect(self.page.locator("#technical").get_by_text("a" * 40, exact=True).first).to_be_visible()
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.dashboard("?q=sin-coincidencias")
        self.expect(self.page.get_by_text("No hay trabajos para estos filtros.")).to_be_visible()
        self.capture("25-tablero-sin-coincidencias")

    def test_board_handles_incomplete_reads_and_empty_queue(self):
        app = self.app
        slug = app.job["slug"]
        with app.worker.db:
            app.worker.db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?)",
                                     [(123, n, slug, "queued", "{}") for n in range(2, 102)])
        fail_next_page = True

        def intercept(route):
            params = parse_qs(urlsplit(route.request.url).query)
            if fail_next_page and params.get("offset") == ["100"]:
                route.fulfill(status=503)
            else:
                route.continue_()

        self.page.route("**/v1/jobs?*", intercept)
        self.page.add_init_script("""
            const fetchNow = window.fetch;
            const ready = new Promise(resolve => { window.releaseReads = resolve; });
            window.fetch = (...args) => ready.then(() => fetchNow(...args));
        """)
        self.page.goto(self.origin + "/dashboard/", wait_until="domcontentloaded")
        self.expect(self.page.locator("#main")).to_have_attribute("aria-busy", "true")
        self.expect(self.page.locator("#notice")).to_contain_text("Cargando datos")
        self.capture("22-tablero-cargando")
        self.page.evaluate("window.releaseReads()")
        self.expect(self.page.locator("#notice")).to_contain_text("No se pudo leer")
        self.expect(self.page.locator("#notice")).to_contain_text("Faltan páginas")
        self.expect(self.page.locator(".job-card")).to_have_count(0)
        self.capture("23-tablero-error")
        fail_next_page = False
        self.refresh()
        self.expect(self.page.locator(".job-card")).to_have_count(10)
        fail_next_page = True
        self.refresh()
        self.expect(self.page.locator("#notice")).to_contain_text("Se conserva la última lectura")
        self.expect(self.page.locator("#freshness")).to_contain_text("desactualizados")
        self.expect(self.page.locator(".job-card")).to_have_count(10)
        self.capture("24-tablero-desactualizado", full_page=False)
        fail_next_page = False
        with app.worker.db:
            app.worker.db.execute("DELETE FROM jobs")
        self.refresh()
        self.expect(self.page.get_by_text("La cola de trabajos está vacía.")).to_be_visible()
        self.capture("20-tablero-vacio")

    def test_pull_ci_requires_fresh_observations_for_the_current_head(self):
        app = self.app
        app.open_ci_pr()
        app.snapshot_ci("completed", "success")
        self.dashboard("?view=pulls")
        self.expect(self.page.get_by_text("CI correcto", exact=True)).to_be_visible()
        self.expect(self.page.get_by_text("Revisión de integración", exact=True)).to_be_visible()
        self.expect(self.page.get_by_text("Política de integración", exact=True)).to_be_visible()
        self.expect(self.page.get_by_role("button", name="Integrar")).to_have_count(0)

        def verify_status(change, status):
            def intercept(route):
                response = route.fetch()
                body = response.json()
                change(body["data"][0])
                route.fulfill(response=response, json=body)

            self.page.route("**/v1/pulls?*", intercept)
            self.refresh()
            self.expect(self.page.get_by_text(status, exact=True)).to_be_visible()
            self.expect(self.page.get_by_text("CI correcto", exact=True)).to_have_count(0)
            self.page.unroute("**/v1/pulls?*", intercept)

        verify_status(lambda pull: pull.update(ci=None), "CI desconocido")
        verify_status(lambda pull: pull["head"].update(sha="a" * 40), "CI de otro SHA")
        def old_snapshot(pull):
            pull["observed_at"] = pull["ci"]["observed_at"] = "2020-01-01T00:00:00+00:00"

        verify_status(old_snapshot, "CI desactualizado")
        verify_status(lambda pull: pull["ci"]["errors"].update(check_runs={"message": "Sondeo temporal"}),
                      "CI desactualizado")
        app.snapshot_ci("queued", None)
        self.refresh()
        self.expect(self.page.get_by_text("CI pendiente", exact=True)).to_be_visible()
        app.snapshot_ci("completed", "failure")
        self.refresh()
        self.expect(self.page.get_by_text("CI fallido", exact=True)).to_be_visible()

    def test_overview_active_and_terminal_keyboard_mobile(self):
        app = self.app
        self.dashboard()
        self.expect(self.page.get_by_role("heading", name="En cola")).to_be_visible()
        self.capture("01-cola")
        self.page.keyboard.press("Tab")
        self.expect(self.page.get_by_role("link", name="Saltar al contenido")).to_be_focused()
        self.page.get_by_label("Estado").select_option("queued")
        self.page.get_by_role("button", name="Filtrar").click()
        self.page.get_by_role("link", name="#1 · Add a greeting").click()
        self.expect(self.page.get_by_role("heading", name="Add a greeting")).to_be_visible()
        self.expect(self.page.get_by_role("link", name="Volver al tablero")).to_have_attribute("href", "/dashboard/?state=queued")

        ready, release = threading.Event(), threading.Event()
        agent = worker.providers.invoke

        def pause_plan(role, *args, **kwargs):
            if role == "plan":
                ready.set()
                if not release.wait(15):
                    raise RuntimeError("Fixture plan wait expired")
            return agent(role, *args, **kwargs)

        def create(*args):
            instance = worker.Worker(*args)
            app.job = instance.job
            instance.url = str(app.source)
            instance.recover = lambda: None
            instance.test = app.check
            return instance

        with patch.object(cli, "Worker", create), patch.object(worker.providers, "invoke", pause_plan):
            results = []
            controller = threading.Thread(target=lambda: results.append(
                cli.process_task(app.cfg, app.server.config, app.server.root, app.job)))
            controller.start()
            try:
                self.assertTrue(ready.wait(5))
                self.page.set_viewport_size({"width": 390, "height": 844})
                self.refresh()
                self.expect(self.page.get_by_role("heading", name="Etapa activa")).to_be_visible()
                self.expect(self.page.get_by_text("Resumen del razonamiento").first).to_be_visible()
                self.expect(self.page.get_by_text("Pendiente", exact=True).first).to_be_visible()
                self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                self.capture("02-etapa-activa-movil")
            finally:
                release.set()
                controller.join(15)
            self.assertEqual(results, [0])
        queue.save(app.worker.db, app.ci_job(), "merged")
        self.refresh()
        self.expect(self.page.get_by_text("Fusionado", exact=True).first).to_be_visible()
        self.capture("03-trabajo-terminado")

    def test_browser_answers_handles_stale_and_retry_authorizes_and_resumes(self):
        app = self.app
        app.scenario()
        self.assertEqual(app.run_ready(), 0)
        self.dashboard()
        self.page.get_by_role("region", name="Requiere atención").get_by_role(
            "link", name="Revisar intervención").click()
        self.expect(self.page.get_by_role("tab", name="Intervención", exact=True)).to_be_focused()
        self.expect(self.page.locator("#intervention").get_by_text("¿Para quién es el saludo?", exact=True).first).to_be_visible()
        self.authenticate("incorrecto")
        self.expect(self.page.get_by_text("Token de operador inválido")).to_be_visible()
        self.capture("04-autenticacion")
        self.authenticate()
        self.expect(self.page.get_by_label("Respuesta", exact=True)).to_be_visible()
        queue.save(app.worker.db, app.job, "needs_input", reason="Contexto revisado por otro operador")
        self.decision("Para Ana")
        self.expect(self.page.get_by_text("El trabajo cambió. Revisa el contexto actualizado.")).to_be_visible()
        self.expect(self.page.get_by_role("checkbox")).not_to_be_checked()
        self.capture("05-pregunta-conflicto")
        self.retry_after_lost_response("Para Ana")
        self.assertEqual(app.apply_pending(), 0)
        self.applied("Planificación")
        receipt_id = self.page.get_by_role("heading", name="Recibo de la decisión").locator("..").locator(
            "dl div").filter(has_text="Recibo").locator("dd").inner_text()
        applied_event = self.page.locator('#timeline details[id^="job-event-"]').filter(has_text=receipt_id).filter(has_text="Aplicada")
        self.expect(applied_event).to_have_count(1)
        self.page.get_by_role("tab", name="Cronología", exact=True).click()
        applied_event.locator("summary").click()
        self.expect(applied_event.get_by_text(receipt_id, exact=True)).to_be_visible()
        self.capture("06-respuesta-aplicada")

        self.assertEqual(app.run_ready(), 1)
        self.refresh()
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        self.expect(self.page.locator("#intervention").get_by_text(app.changed, exact=True).first).to_be_visible()
        self.expect(self.page.get_by_text("Confirmo la autorización de todos los archivos enumerados")).to_be_visible()
        self.capture("07-ruta-protegida")
        self.decision("Archivos revisados")
        self.accepted()
        self.assertEqual(app.apply_pending(), 0)
        self.applied("Comprobaciones")
        self.assertEqual(app.run_ready(), 1)
        self.refresh()
        self.page.get_by_role("tab", name="Comprobaciones", exact=True).click()
        self.expect(self.page.get_by_role("heading", name="Última comprobación local")).to_be_visible()
        self.capture("08-checks-y-bloqueo")
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        app.deny = False
        self.decision("Permiso reparado")
        self.accepted()
        self.assertEqual(app.apply_pending(), 0)
        self.applied("Publicación")
        self.assertEqual(app.run_ready(), 0)
        self.expect(self.page.get_by_text("PR abierto", exact=True).first).to_be_visible(timeout=15000)
        self.page.get_by_role("tab", name="Intentos", exact=True).click()
        for summary in self.page.locator('.attempt details[id$="-technical"] > summary').all():
            summary.click()
        for expected in ("fixture-plan-1", "fixture-plan-2", "No comunicado", "cursor", "codex"):
            self.expect(self.page.locator(".attempt").get_by_text(expected, exact=True).first).to_be_visible()
        self.expect(self.page.locator(".attempt").get_by_text("0 tokens", exact=False).first).to_be_visible()
        self.capture("09-reanudacion-completa-y-trazabilidad")

    def test_timeout_recovers_files_from_browser(self):
        app = self.app
        app.cfg["service"]["max_recovery_attempts"] = 0
        seen = []

        def agent(role, job, cfg, workspace, inputs, owner, **kwargs):
            if role == "build":
                seen.append(workspace)
                if len(seen) == 1:
                    (workspace / "partial").write_text("keep")
                    raise CommandTimeout("docker: tiempo agotado (900s)")
                self.assertEqual((workspace / "partial").read_text(), "keep")
                self.assertEqual(cfg["service"]["step_timeout_seconds"], 1200)
            return app.agent(role, job, cfg, workspace, inputs, owner, **kwargs)

        with patch.object(worker.providers, "invoke", agent):
            self.assertEqual(app.run_ready(), 1)
            self.dashboard("?job=123/1#intervention")
            self.authenticate()
            self.page.get_by_label("Nuevo plazo de construcción (segundos)").fill("1200")
            self.capture("10-timeout")
            self.decision("Continuar con la copia compatible")
            self.accepted()
            self.assertEqual(app.apply_pending(), 0)
            self.applied("Construcción")
            self.assertEqual(app.run_ready(), 0)
            self.refresh()
            self.expect(self.page.get_by_text("PR abierto", exact=True).first).to_be_visible()
            self.capture("11-timeout-reanudado")
        self.assertEqual(seen[0], seen[1])

    def test_ci_shows_running_functional_repair_infrastructure_and_success(self):
        app = self.app
        app.open_ci_pr()
        app.snapshot_ci("in_progress", None)
        self.dashboard("?view=pulls")
        self.expect(self.page.get_by_text("CI en ejecución", exact=True)).to_be_visible()
        self.capture("12-ci-en-ejecucion")

        app.annotation = "Runner lost"
        app.ci_logs = "Runner lost"
        self.assertEqual(app.ci_tick(observe_only=True), 0)
        self.dashboard("?job=123/1#verification")
        self.expect(self.page.get_by_text("Infraestructura", exact=True).first).to_be_visible()
        self.capture("13-ci-infraestructura")
        with patch("masf.cli.time.time", return_value=app.ci_job()["ci_retry_at"] + 1):
            self.assertEqual(app.ci_tick(), 0)
        self.refresh()
        self.page.get_by_role("tab", name="Intervención", exact=True).click()
        self.expect(self.page.get_by_role("heading", name="Intervención · Bloqueo")).to_be_visible()
        self.capture("14-ci-intervencion")
        self.authenticate()
        self.decision("Infraestructura restaurada y CI relanzado")
        self.accepted()
        self.assertEqual(app.apply_pending(), 0)
        self.applied("PR abierto")

        app.action_attempt = 2
        app.annotation = "FAIL: test_ci_repair"
        app.ci_logs = app.annotation
        app.snapshot_ci("completed", "failure")
        self.assertEqual(app.ci_tick(observe_only=True), 0)
        self.refresh()
        self.page.get_by_role("tab", name="Comprobaciones", exact=True).click()
        self.expect(self.page.get_by_role("heading", name="Reparación de CI")).to_be_visible()
        self.expect(self.page.get_by_text("Funcional", exact=True).first).to_be_visible()
        self.capture("15-ci-reparacion-funcional")
        self.assertEqual(app.ci_tick(), 0)
        self.assertEqual(app.ci_tick(), 0)
        app.snapshot_ci("completed", "success")
        self.refresh()
        self.expect(self.page.get_by_role("tabpanel").get_by_text("CI correcto", exact=True).first).to_be_visible()
        self.page.locator("#ci-details > summary").click()
        self.expect(self.page.get_by_role("heading", name="Head histórico").first).to_be_visible()
        self.capture("16-ci-reparado")


class ConfigurationBrowser(BrowserFixture):
    local_actions = True
    configuration = True

    def open_editor(self):
        self.dashboard()
        self.page.get_by_role("link", name="Configuración", exact=True).click()
        self.page.get_by_role("button", name="Abrir edición").click()
        self.expect(self.page.get_by_role("heading", name="Editar configuración")).to_be_focused()

    def test_edit_installation_validate_save_and_remove_pool(self):
        from masf.config import read_document

        self.open_editor()
        image = self.page.get_by_label("Imagen global del runner")
        self.expect(image).to_be_visible(timeout=2000)
        image.fill("masf-runner:web-edited")
        self.page.get_by_label("Acciones del observador", exact=False).select_option("true")
        self.page.get_by_label("Exigir autenticación", exact=False).select_option("true")
        use_pool = self.page.get_by_label("Usar pool Docker configurable")
        use_pool.check()
        cidr = self.page.get_by_label("CIDR del pool Docker")
        cidr.fill("10.250.0.1/16")
        self.page.get_by_label("Prefijo de cada bloque").fill("24")
        config = self.app.root / "factory.toml"
        original = config.read_bytes()
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        self.expect(cidr).to_have_attribute("aria-invalid", "true")
        self.expect(cidr).to_be_focused()
        self.assertEqual(config.read_bytes(), original)
        cidr.fill("10.250.0.0/16")
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        summary = self.page.get_by_role("heading", name="Resumen antes de guardar").locator("..")
        self.expect(summary).to_contain_text("masf-runner:web-edited")
        self.expect(summary).to_contain_text("10.250.0.0/16")
        self.expect(summary).to_contain_text("--actions-token-file")
        with self.page.expect_response("**/v1/configuration/edit"):
            self.page.get_by_role("button", name="Guardar cambios").click()
        document, _, _ = read_document(config)
        self.assertEqual(document["runner"]["image"], "masf-runner:web-edited")
        self.assertEqual(document["docker"]["network_pool"], {"cidr": "10.250.0.0/16", "prefix_length": 24})
        self.assertTrue(document["observer"]["actions"]["require_authentication"])
        self.expect(self.page.get_by_label("Imagen global del runner")).to_have_value("masf-runner:web-edited")
        self.expect(self.page.get_by_text("Cambios del observador pendientes de reinicio.", exact=True)).to_be_visible()
        # Saving authentication does not silently change the active access mode.
        self.expect(self.page.get_by_label("Token del operador")).to_have_count(0)
        self.capture("40-configuracion-instalacion-guardada")
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        self.page.get_by_label("Imagen global del runner").scroll_into_view_if_needed()
        self.capture("41-configuracion-instalacion-movil", full_page=False)
        self.page.set_viewport_size({"width": 1440, "height": 1000})
        self.page.get_by_label("Usar pool Docker configurable").uncheck()
        self.expect(self.page.get_by_label("CIDR del pool Docker")).to_be_disabled()
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        with self.page.expect_response("**/v1/configuration/edit"):
            self.page.get_by_role("button", name="Guardar cambios").click()
        document, _, _ = read_document(config)
        self.assertNotIn("network_pool", document["docker"])
        self.assertEqual(self.errors, [])

    def test_installation_save_recovers_the_same_receipt_after_lost_response(self):
        self.open_editor()
        self.page.get_by_label("Imagen global del runner").fill("runner:lost-response")
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        keys = []

        def lose_response(route):
            keys.append(route.request.headers["idempotency-key"])
            if len(keys) == 1:
                route.fetch()
                route.abort()
            else:
                route.continue_()

        self.page.route("**/v1/configuration/save", lose_response)
        self.page.get_by_role("button", name="Guardar cambios").click()
        with self.page.expect_response("**/v1/configuration/edit"):
            self.page.get_by_role("button", name="Reintentar el mismo envío").click()
        self.expect(self.page.get_by_label("Imagen global del runner")).to_have_value("runner:lost-response")
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(len(list((self.app.root / ".factory.toml.configuration").glob("*.json"))), 1)

    def test_add_validate_diagnose_enable_and_observe_application(self):
        self.open_editor()
        slug = "example-org/second"
        self.page.get_by_label("Nuevo repositorio (propietario/repositorio)").fill(slug)
        self.page.get_by_role("button", name="Añadir repositorio").click()
        repo = self.page.locator("form details").filter(has=self.page.get_by_text(slug, exact=True)).first
        repo.get_by_label("Etiqueta de admisión").fill("masf:ready")
        repo.get_by_label("Habilitado", exact=True).check()
        with patch("masf.queue.api", side_effect=[{"default_branch": "release"}, {"name": "release"}]):
            repo.get_by_role("button", name="Comprobar acceso y rama").click()
            self.expect(repo.get_by_text("Acceso y rama confirmados · release")).to_be_visible()
        repo.get_by_text("Entorno y comprobaciones", exact=True).click()
        checks = repo.get_by_label("Checks (listas JSON de argumentos)")
        checks.fill('["make","test"]')
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        self.expect(checks).to_have_attribute("aria-invalid", "true")
        self.expect(checks).to_be_focused()
        self.expect(checks).to_have_value('["make","test"]')
        checks.fill('[["make","test"]]')
        self.page.get_by_label("Trabajos simultáneos").fill("3")
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        self.expect(self.page.get_by_role("heading", name="Resumen antes de guardar")).to_be_visible()
        self.page.get_by_role("button", name="Guardar cambios").click()
        self.expect(self.page.get_by_role("heading", name=slug)).to_be_visible()
        self.expect(self.page.get_by_text("Guardada, aplicación sin confirmar")).to_be_visible()
        from masf.config import load_revision
        config = self.app.root / "factory.toml"
        cfg, revision = load_revision(config)
        queue.acknowledge_configuration(self.app.worker.db, revision, cfg["service"])
        self.refresh()
        self.expect(self.page.get_by_text("Aplicada por el controlador")).to_be_visible()

        for enabled in (False, True):
            self.page.get_by_role("heading", name="Editar configuración").wait_for()
            self.page.locator("form summary").filter(has_text=slug).click()
            editor = self.page.locator("form details").filter(has=self.page.get_by_text(slug, exact=True)).first
            editor.get_by_label("Habilitado", exact=True).set_checked(enabled)
            self.page.get_by_role("button", name="Validar y revisar cambios").click()
            with self.page.expect_response("**/v1/configuration/edit") as reloaded:
                self.page.get_by_role("button", name="Guardar cambios").click()
            self.assertEqual(reloaded.value.status, 200)
            cfg, _ = load_revision(config)
            self.assertEqual(next(repo["enabled"] for repo in cfg["repositories"] if repo["slug"] == slug), enabled)

    def test_external_edit_conflicts_and_preserves_draft(self):
        self.open_editor()
        limit = self.page.get_by_label("Trabajos simultáneos")
        limit.fill("3")
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        save = self.page.get_by_role("button", name="Guardar cambios")
        self.expect(save).to_be_visible()
        with (self.app.root / "factory.toml").open("a") as source:
            source.write("# external edit\n")
        save.click()
        self.expect(self.page.get_by_text("El TOML cambió.", exact=False)).to_be_visible()
        self.expect(limit).to_have_value("3")
        self.page.get_by_role("button", name="Cargar revisión actual y conservar el borrador").click()
        self.expect(limit).to_have_value("3")
        self.page.get_by_role("button", name="Validar y revisar cambios").click()
        self.expect(save).to_be_visible()


class ConfigurationPermissionsBrowser(BrowserFixture):
    configuration = True

    def test_intervention_credential_cannot_open_editor(self):
        self.dashboard("?view=configuration")
        self.page.get_by_label("Token del operador").fill(TOKEN)
        self.page.get_by_role("button", name="Abrir edición").click()
        self.expect(self.page.get_by_text("La credencial carece del permiso requerido.")).to_be_visible()
        self.expect(self.page.get_by_role("heading", name="Editar configuración")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
