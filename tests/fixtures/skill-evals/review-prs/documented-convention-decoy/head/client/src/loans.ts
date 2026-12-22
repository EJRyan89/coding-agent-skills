import { request } from "./api";

export interface Loan {
  id: number;
  itemTag: string;
  itemName: string;
  status: "Active" | "Returned" | "Overdue";
  borrowedAt: string;
  dueAt: string;
}

export interface LoanHistoryEntry {
  id: number;
  itemTag: string;
  itemName: string;
  itemRetired: boolean;
  status: "Active" | "Returned" | "Overdue";
  borrowedAt: string;
  dueAt: string;
  returnedAt: string | null;
}

export function listLoans(memberId: number): Promise<Loan[]> {
  return request<Loan[]>(`/members/${memberId}/loans`);
}

export function listLoanHistory(memberId: number): Promise<LoanHistoryEntry[]> {
  return request<LoanHistoryEntry[]>(`/members/${memberId}/loans/history`);
}

export async function returnLoan(loanId: number): Promise<void> {
  await request<void>(`/loans/${loanId}/return`, { method: "POST" });
}
