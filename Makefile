IMAGE_NAME ?= yubi-portfolio:latest
RESULTS_DIR ?= $(CURDIR)/results
SERVE ?= 1

.PHONY: build run test clean

build:
	docker build --target runtime -t $(IMAGE_NAME) .

run: build
	@mkdir -p "$(RESULTS_DIR)"
	@if [ -t 0 ] && [ -t 1 ] && [ "$(SERVE)" != "0" ] && [ "$$CI" != "true" ]; then \
		docker run --rm -it -p 8000:8000 -e SERVE=$(SERVE) -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME); \
	else \
		docker run --rm --network none -e SERVE=0 -e CI=true -v "$(RESULTS_DIR):/app/results" $(IMAGE_NAME); \
	fi

test:
	docker build --target test -t $(IMAGE_NAME)-test .
	docker run --rm --network none $(IMAGE_NAME)-test -v

clean:
	rm -rf results .pytest_cache .hypothesis frontend/dist
