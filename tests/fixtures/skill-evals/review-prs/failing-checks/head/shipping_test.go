package checkout

import "testing"

func TestShippingCostsMoreForAHeavierOrder(t *testing.T) {
	if cost := ShippingCost(Order{Total: 1000, Weight: 4}); cost != 500 {
		t.Fatalf("a 4 kg order was charged %d for shipping, want 500", cost)
	}
}

func TestAnOrderOfTheFreeShippingTotalShipsFree(t *testing.T) {
	if cost := ShippingCost(Order{Total: 5000, Weight: 2}); cost != 0 {
		t.Fatalf("an order of 5000 was charged %d for shipping, want 0", cost)
	}
}
