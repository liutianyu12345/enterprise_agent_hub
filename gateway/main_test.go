package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"gateway/client"

	"github.com/gin-gonic/gin"
)

func TestProxyAgent(t *testing.T) {
	tests := []struct {
		name, body, contentType string
		upstreamStatus          int
		wantBody                string
	}{
		{
			name: "forwards one end marker", body: "data: {\"status\":\"COMPLETED\"}\n\ndata: [DONE]\n\n",
			contentType: "text/event-stream", upstreamStatus: http.StatusOK,
			wantBody: "data: {\"status\":\"COMPLETED\"}\n\ndata: [DONE]\n\n",
		},
		{
			name: "preserves approval conflict", body: "{\"detail\":\"not waiting\"}",
			contentType: "application/json", upstreamStatus: http.StatusConflict,
			wantBody: "{\"detail\":\"not waiting\"}",
		},
		{
			name: "signals truncated stream", body: "data: {\"status\":\"PROCESSING\"}\n\n",
			contentType: "text/event-stream", upstreamStatus: http.StatusOK,
			wantBody: "data: {\"status\":\"PROCESSING\"}\n\n\n\ndata: {\"error\":\"Agent 流提前中断。\"}\n\ndata: [DONE]\n\n",
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodPost || r.URL.Path != "/approve" {
					t.Errorf("unexpected upstream request %s %s", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", tc.contentType)
				w.WriteHeader(tc.upstreamStatus)
				fmt.Fprint(w, tc.body)
			}))
			defer upstream.Close()

			router := gin.New()
			router.POST("/approve", proxyAgent(client.NewAgentClient(upstream.URL), "/approve"))
			recorder := httptest.NewRecorder()
			router.ServeHTTP(recorder, httptest.NewRequest(http.MethodPost, "/approve", strings.NewReader("{}")))
			if recorder.Code != tc.upstreamStatus || recorder.Body.String() != tc.wantBody {
				t.Fatalf("got %d %q, want %d %q", recorder.Code, recorder.Body.String(), tc.upstreamStatus, tc.wantBody)
			}
		})
	}
}
