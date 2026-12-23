package storefront

import "testing"

func TestANewOrderCanBeCancelled(t *testing.T) {
	if !CanCancel(Order{Status: "placed", Paid: true, Total: 40, AgeDays: 1}) {
		t.Fatal("a new order cannot be cancelled")
	}
}

func TestAShippedOrderCannotBeCancelled(t *testing.T) {
	if CanCancel(Order{Status: "shipped", Paid: true, Total: 40, AgeDays: 1}) {
		t.Fatal("a shipped order can be cancelled")
	}
}

func TestALargeOrderIsHeld(t *testing.T) {
	if CanCancel(Order{Status: "placed", Paid: true, Total: 1500, AgeDays: 1}) {
		t.Fatal("a large order can be cancelled")
	}
}
