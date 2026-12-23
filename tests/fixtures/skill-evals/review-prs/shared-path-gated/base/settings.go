// Package storefront holds the order rules every storefront deployment runs.
package storefront

import (
	"os"
	"strconv"
)

// CancelWindowDays is how many days a customer may cancel an order in, read once at start-up.
var CancelWindowDays = envInt("CANCEL_WINDOW_DAYS", 14)

func envInt(name string, fallback int) int {
	value, err := strconv.Atoi(os.Getenv(name))
	if err != nil {
		return fallback
	}
	return value
}
