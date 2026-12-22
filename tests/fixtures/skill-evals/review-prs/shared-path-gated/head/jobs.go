package storefront

// ExpireUnpaid cancels each unpaid order the customer could still cancel, and keeps the rest. Every deployment runs it
// nightly.
func ExpireUnpaid(orders []Order) []Order {
	kept := make([]Order, 0, len(orders))
	for _, order := range orders {
		if !order.Paid && CanCancel(order) {
			order.Status = "cancelled"
		}
		kept = append(kept, order)
	}
	return kept
}
