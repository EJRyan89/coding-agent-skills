import { request } from "./api";

export interface Loan {
  id: number;
  itemTag: string;
  itemName: string;
  status: "Active" | "Returned" | "Overdue";
  borrowedAt: string;
  dueAt: string;
}

export interface ActiveLoanCount {
  count: number;
}

export function listLoans(memberId: number): Promise<Loan[]> {
  return request<Loan[]>(`/members/${memberId}/loans`);
}

export async function returnLoan(loanId: number): Promise<void> {
  await request<void>(`/loans/${loanId}/return`, { method: "POST" });
}

export async function countActiveLoans(memberId: number): Promise<number> {
  const { count } = await request<ActiveLoanCount>(`/members/${memberId}/loans/active-count`);
  return count;
}
