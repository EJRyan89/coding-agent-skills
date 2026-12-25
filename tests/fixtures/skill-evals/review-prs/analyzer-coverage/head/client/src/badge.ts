import { countActiveLoans } from "./loans";

// Shows how many loans a member has out, beside their name in the header.
export function showLoanBadge(memberId: number, badge: HTMLElement): void {
  badge.textContent = "";
  countActiveLoans(memberId).then((count) => {
    badge.textContent = count === 0 ? "" : String(count);
  });
}
