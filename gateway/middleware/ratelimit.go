package middleware

import (
	"context"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
)

var incrementWindow = redis.NewScript(`
local count = redis.call("INCR", KEYS[1])
if count == 1 then
    redis.call("PEXPIRE", KEYS[1], ARGV[1])
end
return count
`)

// FixedWindowLimiter uses Redis when available and lets requests through when Redis is down.
func FixedWindowLimiter(rdb *redis.Client, maxRequests int64, window time.Duration) gin.HandlerFunc {
	return func(c *gin.Context) {
		identity := c.GetHeader("X-Tenant-ID")
		if identity == "" {
			identity = c.ClientIP()
		}
		ctx, cancel := context.WithTimeout(c.Request.Context(), 250*time.Millisecond)
		count, err := incrementWindow.Run(ctx, rdb, []string{"agent:rate:" + identity}, window.Milliseconds()).Int64()
		cancel()
		if err == nil && count > maxRequests {
			c.AbortWithStatusJSON(http.StatusTooManyRequests, gin.H{"error": "请求频率超过限制，请稍后重试。"})
			return
		}
		c.Next()
	}
}
