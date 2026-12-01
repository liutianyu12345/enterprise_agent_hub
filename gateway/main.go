package main

import (
	"bufio"
	"context"
	_ "embed"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	"gateway/client"
	"gateway/middleware"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
)

//go:embed web/index.html
var indexHTML []byte

func main() {
	agentURL := os.Getenv("AGENT_URL")
	if agentURL == "" {
		agentURL = "http://127.0.0.1:8000"
	}
	r := gin.Default()
	if err := r.SetTrustedProxies(nil); err != nil {
		log.Fatal(err)
	}
	r.GET("/health", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"status": "ok", "server": "Go Gateway"})
	})
	r.GET("/", func(c *gin.Context) {
		c.Data(http.StatusOK, "text/html; charset=utf-8", indexHTML)
	})

	api := r.Group("/api/v1/agent")
	if addr := os.Getenv("REDIS_ADDR"); addr != "" {
		rdb := redis.NewClient(&redis.Options{
			Addr:                  addr,
			ContextTimeoutEnabled: true,
			MaxRetries:            -1,
		})
		defer rdb.Close()
		api.Use(middleware.FixedWindowLimiter(rdb, 30, time.Minute))
	}
	agent := client.NewAgentClient(agentURL)
	api.POST("/stream", proxyAgent(agent, "/stream"))
	api.POST("/approve", proxyAgent(agent, "/approve"))

	addr := os.Getenv("GATEWAY_ADDR")
	if addr == "" {
		addr = "127.0.0.1:8080"
	}
	log.Fatal(r.Run(addr))
}

func proxyAgent(agent *client.AgentClient, path string) gin.HandlerFunc {
	return func(c *gin.Context) {
		body, err := io.ReadAll(http.MaxBytesReader(c.Writer, c.Request.Body, 32<<10))
		if err != nil {
			status := http.StatusBadRequest
			var tooLarge *http.MaxBytesError
			if errors.As(err, &tooLarge) {
				status = http.StatusRequestEntityTooLarge
			}
			c.JSON(status, gin.H{"error": "无法读取请求内容或请求体过大。"})
			return
		}

		ctx, cancel := context.WithTimeout(c.Request.Context(), 120*time.Second)
		defer cancel()
		resp, err := agent.Forward(ctx, path, body)
		if err != nil {
			status := http.StatusBadGateway
			if errors.Is(ctx.Err(), context.DeadlineExceeded) {
				status = http.StatusGatewayTimeout
			}
			if c.Request.Context().Err() == nil {
				c.JSON(status, gin.H{"error": "Agent 服务暂不可用。"})
			}
			return
		}
		defer resp.Body.Close()

		if resp.StatusCode != http.StatusOK {
			c.Header("Content-Type", resp.Header.Get("Content-Type"))
			c.Status(resp.StatusCode)
			_, _ = io.Copy(c.Writer, io.LimitReader(resp.Body, 32768))
			return
		}
		if !strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream") {
			c.JSON(http.StatusBadGateway, gin.H{"error": "Agent 返回了无效的响应类型。"})
			return
		}

		c.Header("Content-Type", "text/event-stream; charset=utf-8")
		c.Header("Cache-Control", "no-cache")
		c.Header("X-Accel-Buffering", "no")
		c.Writer.WriteHeaderNow()
		c.Writer.Flush()

		reader := bufio.NewReader(resp.Body)
		for {
			line, readErr := reader.ReadString('\n')
			if _, err := io.WriteString(c.Writer, line); err != nil {
				return
			}
			if strings.TrimRight(line, "\r\n") == "" {
				c.Writer.Flush()
			}
			if strings.TrimSpace(line) == "data: [DONE]" {
				_, _ = fmt.Fprint(c.Writer, "\n")
				c.Writer.Flush()
				return
			}
			if readErr != nil {
				if c.Request.Context().Err() == nil {
					_, _ = fmt.Fprint(c.Writer, "\n\ndata: {\"error\":\"Agent 流提前中断。\"}\n\ndata: [DONE]\n\n")
					c.Writer.Flush()
				}
				return
			}
		}
	}
}
