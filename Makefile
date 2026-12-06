IMAGE_NAME ?= yubi-portfolio:latest
RESULTS_DIR ?= $(CURDIR)/results
SERVE ?= 1

.PHONY: build run run-headless serve test clean

build:
	docker build --target runtime -t $(IMAGE_NAME) .

ifeq ($(OS),Windows_NT)
run: build
	powershell -NoProfile -Command "New-Item -ItemType Directory -Force -Path '$(RESULTS_DIR)' | Out-Null; if ('$(SERVE)' -ne '0' -and $$env:CI -ne 'true' -and -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) { docker run --rm -it -p 8000:8000 -e SERVE=$(SERVE) -v '$(RESULTS_DIR):/app/results' $(IMAGE_NAME) } else { docker run --rm --network none -e SERVE=0 -e CI=true -v '$(RESULTS_DIR):/app/results' $(IMAGE_NAME) }; exit $$LASTEXITCODE"

run-headless: build
	powershell -NoProfile -Command "New-Item -ItemType Directory -Force -Path '$(RESULTS_DIR)' | Out-Null; docker run --rm --network none -e SERVE=0 -e CI=true -v '$(RESULTS_DIR):/app/results' $(IMAGE_NAME); exit $$LASTEXITCODE"

serve: build
	powershell -NoProfile -Command "New-Item -ItemType Directory -Force -Path '$(RESULTS_DIR)' | Out-Null; docker run --rm --init -p 8000:8000 -e SERVE=1 -v '$(RESULTS_DIR):/app/results' $(IMAGE_NAME); exit $$LASTEXITCODE"

clean:
	powershell -NoProfile -Command "Remove-Item -Recurse -Force -ErrorAction SilentlyContinue results, .pytest_cache, .hypothesis, frontend/dist"
else
run: build
	@mkdir -p "$(RESULTS_DIR)"
	@if [ -t 0 ] && [ -t 1 ] && [ "$(SERVE)" != "0" ] && [ "$$CI" != "true" ]; then \
		docker run --rm -it -p 8000:8000 -e SERVE=$(SERVE) -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME); \
	else \
		docker run --rm --network none -e SERVE=0 -e CI=true -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME); \
	fi

run-headless: build
	@mkdir -p "$(RESULTS_DIR)"
	docker run --rm --network none -e SERVE=0 -e CI=true -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME)

serve: build
	@mkdir -p "$(RESULTS_DIR)"
	docker run --rm --init -p 8000:8000 -e SERVE=1 -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME)

clean:
	rm -rf results .pytest_cache .hypothesis frontend/dist
endif

test:
	docker build --target test -t $(IMAGE_NAME)-test .
	docker run --rm --network none $(IMAGE_NAME)-test -v
