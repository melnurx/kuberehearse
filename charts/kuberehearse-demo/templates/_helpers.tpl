{{/* Expand the chart name. */}}
{{- define "kuberehearse-demo.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Create a release-qualified name, unless the release already contains the chart name. */}}
{{- define "kuberehearse-demo.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/* Chart name and version for the chart label. */}}
{{- define "kuberehearse-demo.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Common Kubernetes and Helm labels. */}}
{{- define "kuberehearse-demo.labels" -}}
helm.sh/chart: {{ include "kuberehearse-demo.chart" . }}
{{ include "kuberehearse-demo.selectorLabels" . }}
app.kubernetes.io/version: {{ .Values.app.version | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* Immutable selector labels. */}}
{{- define "kuberehearse-demo.selectorLabels" -}}
app.kubernetes.io/name: {{ include "kuberehearse-demo.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/* Selector labels for the Prometheus component. */}}
{{- define "kuberehearse-demo.prometheusSelectorLabels" -}}
app.kubernetes.io/name: {{ include "kuberehearse-demo.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: prometheus
{{- end }}
