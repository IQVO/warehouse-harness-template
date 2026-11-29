{{- define "demo.selector" -}}
app.kubernetes.io/name: demo
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "demo.image" -}}
{{ .repository }}:{{ .tag | default "1.2.3" }}
{{- end -}}
