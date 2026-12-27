{{/*
Expand the name of the chart.
*/}}
{{- define "bindarr.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a fully qualified app name. We truncate at 63 chars because some
Kubernetes name fields are limited to 63 (DNS-1123 subdomain).
*/}}
{{- define "bindarr.fullname" -}}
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

{{- define "bindarr.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "bindarr.labels" -}}
helm.sh/chart: {{ include "bindarr.chart" . }}
{{ include "bindarr.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "bindarr.selectorLabels" -}}
app.kubernetes.io/name: {{ include "bindarr.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "bindarr.dataPvcName" -}}
{{- if .Values.persistence.existingClaim }}
{{- .Values.persistence.existingClaim }}
{{- else }}
{{- printf "%s-data" (include "bindarr.fullname" .) }}
{{- end }}
{{- end }}

{{- define "bindarr.libraryPvcName" -}}
{{- if .Values.libraryVolume.existingClaim }}
{{- .Values.libraryVolume.existingClaim }}
{{- else }}
{{- printf "%s-library" (include "bindarr.fullname" .) }}
{{- end }}
{{- end }}
