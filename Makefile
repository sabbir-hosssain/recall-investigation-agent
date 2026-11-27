.PHONY: universe score demo traces viewer test
universe: ; uv run python -m data.generator.build
score:    ; @if [ -f scoring/run.py ]; then RECALL_MODE=replay uv run python -m scoring.run --mode replay; else echo "make score: placeholder until S1.7 adds scoring/run.py"; fi
demo:     ; uv sync && RECALL_MODE=replay uv run recall demo
traces:   ; RECALL_MODE=replay uv run recall trace
viewer:   ; RECALL_MODE=replay uv run recall trace && uv run python -m http.server 8000 -d viewer
test:     ; uv run pytest -q
