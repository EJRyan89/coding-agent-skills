package checkout

// Order is what a customer pays for: Total in cents and Weight in kilograms.
type Order struct {
	Total  int
	Weight int
}

const (
	shippingBase        = 300
	shippingPerKilogram = 50
	// freeShippingFrom is the smallest total, in cents, that ships free.
	freeShippingFrom = 5000
)

// ShippingCost is what the order's delivery costs, in cents.
func ShippingCost(order Order) int {
	if order.Total > freeShippingFrom {
		return 0
	}
	return shippingBase + shippingPerKilogram*order.Weight
}
