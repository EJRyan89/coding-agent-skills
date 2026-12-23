package storefront

// CancelButtonShown reports whether the order page offers the customer a cancel button.
func CancelButtonShown(order Order) bool {
	return CanCancel(order)
}
