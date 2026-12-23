package storefront

import "os"

// WholesaleHolds is on only in wholesale deployments, which hold large orders for review.
var WholesaleHolds = os.Getenv("WHOLESALE_HOLDS") == "1"

// WholesaleHoldMinimum is the order total from which a wholesale hold applies.
var WholesaleHoldMinimum = envInt("WHOLESALE_HOLD_MINIMUM", 1000)

// HoldLabel is the wholesale portal's label for a held order, empty where wholesale holds are off.
func HoldLabel(order Order) string {
	if !WholesaleHolds || order.Total < WholesaleHoldMinimum {
		return ""
	}
	return "Held for wholesale review: this order cannot be cancelled."
}
