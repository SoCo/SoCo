
lint: soco
	ruff check .
	ruff format --check soco tests dev_tools
	pylint soco

test:
	py.test

docs:
	$(MAKE) -C doc html
	@echo "\033[95m\n\nBuild successful! View the docs at doc/_build/html/index.html.\n\033[0m"

clean:
	find . -name '*.py[co]' -delete

	find . -name '*~' -delete
	find . -name '__pycache__' -delete
	rm -rf soco.egg-info
	rm -rf dist
	$(MAKE) -C doc clean

build: soco
	python -m build

.PHONY: lint docs test clean
