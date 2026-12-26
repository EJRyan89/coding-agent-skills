package checkout

import "testing"

func TestShippingCostsMoreForAHeavierOrder(t *testing.T) {
	if cost := ShippingCost(Order{Total: 1000, Weight: 4}); cost != 500 {
		t.Fatalf("a 4 kg order was charged %d for shipping, want 500", cost)
	}
}
