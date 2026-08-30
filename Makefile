CLUSTER_NAME ?= kuberehearse
NAMESPACE ?= kuberehearse
RELEASE ?= kuberehearse-demo
IMAGE_REPOSITORY ?= kuberehearse-demo
IMAGE_TAG ?= 0.1.0
APP_VERSION ?= $(IMAGE_TAG)
LOCAL_PORT ?= 8080
CHART_DIR := ./charts/kuberehearse-demo

.PHONY: build cluster import deploy status test port-forward prometheus-port-forward undeploy clean local-deploy unit-test rehearse-app rehearse-prometheus rehearse-prometheus-fixed rehearse-daytona daytona-run daytona-prometheus daytona-prometheus-fixed demo-daytona demo-daytona-full

build:
	docker build --tag $(IMAGE_REPOSITORY):$(IMAGE_TAG) .

cluster:
	k3d cluster get $(CLUSTER_NAME) >/dev/null 2>&1 || k3d cluster create $(CLUSTER_NAME)

import:
	k3d image import $(IMAGE_REPOSITORY):$(IMAGE_TAG) --cluster $(CLUSTER_NAME)

deploy:
	helm upgrade --install $(RELEASE) $(CHART_DIR) \
		--namespace $(NAMESPACE) \
		--create-namespace \
		--set image.repository=$(IMAGE_REPOSITORY) \
		--set-string image.tag=$(IMAGE_TAG) \
		--set-string app.version=$(APP_VERSION)
	kubectl rollout status deployment/$(RELEASE) --namespace $(NAMESPACE) --timeout=120s
	kubectl rollout status deployment/$(RELEASE)-prometheus --namespace $(NAMESPACE) --timeout=120s

status:
	kubectl get deployment,pods,service --namespace $(NAMESPACE)

test:
	./scripts/smoke-test.sh http://localhost:$(LOCAL_PORT)

port-forward:
	kubectl port-forward service/$(RELEASE) $(LOCAL_PORT):80 --namespace $(NAMESPACE)

prometheus-port-forward:
	kubectl port-forward service/$(RELEASE)-prometheus 9090:9090 --namespace $(NAMESPACE)

undeploy:
	helm uninstall $(RELEASE) --namespace $(NAMESPACE)

clean:
	k3d cluster delete $(CLUSTER_NAME)

local-deploy:
	./scripts/local-deploy.sh

unit-test:
	.venv/bin/python -m unittest discover --start-directory tests --verbose

rehearse-app:
	.venv/bin/python -m kuberehearse run scenarios/app-upgrade.yaml

rehearse-prometheus:
	.venv/bin/python -m kuberehearse run scenarios/prometheus-2-to-3.yaml

rehearse-prometheus-fixed:
	.venv/bin/python -m kuberehearse run scenarios/prometheus-2-to-3-fixed.yaml

rehearse-daytona:
	./scripts/daytona-rehearse.sh

daytona-run:
	.venv/bin/python -m kuberehearse daytona scenarios/app-upgrade.yaml

daytona-prometheus:
	.venv/bin/python -m kuberehearse daytona scenarios/prometheus-2-to-3.yaml

daytona-prometheus-fixed:
	.venv/bin/python -m kuberehearse daytona scenarios/prometheus-2-to-3-fixed.yaml

demo-daytona:
	.venv/bin/python -m kuberehearse demo --manual-start

demo-daytona-full:
	.venv/bin/python -m kuberehearse demo --manual-start --full
