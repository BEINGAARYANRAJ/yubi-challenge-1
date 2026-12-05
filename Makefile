PYTHON ?= python
PYTHONPATH := src

.PHONY: run test bench docker-run

run:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m unittest discover -s tests -v
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m bond_engine.cli --bench-count 1000 --workers 4

test:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m unittest discover -s tests -v

bench:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m bond_engine.cli --bench-count 2000 --workers 4

docker-run:
	docker build -t yubi-bond-pricing:latest .
	docker run --rm yubi-bond-pricing:latest
