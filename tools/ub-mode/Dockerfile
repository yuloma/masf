ARG TOOLCHAIN_BASE=masf-runner:issue46-bootstrap
FROM ${TOOLCHAIN_BASE}
COPY --chmod=0755 ub-mode-check /opt/masf-tools/ub-mode-check
COPY toolchain.json /opt/masf-tools/toolchain.json
COPY prepare.py /opt/masf-tools/prepare.py
RUN /opt/masf-tools/venv/bin/python3 -I /opt/masf-tools/prepare.py /opt/masf-tools --verify
