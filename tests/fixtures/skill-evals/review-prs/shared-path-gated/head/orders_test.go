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

func TestALargeOrderIsHeldWhereWholesaleHoldsAreOn(t *testing.T) {
	defer func(held bool) { WholesaleHolds = held }(WholesaleHolds)
	WholesaleHolds = true
	if CanCancel(Order{Status: "placed", Paid: true, Total: 1500, AgeDays: 1}) {
		t.Fatal("a large order can be cancelled where wholesale holds are on")
	}
}

func TestALargeOrderCanBeCancelledWhereWholesaleHoldsAreOff(t *testing.T) {
	defer func(held bool) { WholesaleHolds = held }(WholesaleHolds)
	WholesaleHolds = false
	if !CanCancel(Order{Status: "placed", Paid: true, Total: 1500, AgeDays: 1}) {
		t.Fatal("a large order cannot be cancelled where wholesale holds are off")
	}
}
