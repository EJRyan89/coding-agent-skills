package storefront

// Order is a customer's order as every deployment stores it.
type Order struct {
	Status  string
	Paid    bool
	Total   int
	AgeDays int
}

// CanCancel reports whether the customer may still cancel the order.
func CanCancel(order Order) bool {
	switch order.Status {
	case "shipped", "delivered", "cancelled":
		return false
	}
	if WholesaleHolds && order.Total >= WholesaleHoldMinimum {
		return false
	}
	return order.AgeDays <= CancelWindowDays
}
