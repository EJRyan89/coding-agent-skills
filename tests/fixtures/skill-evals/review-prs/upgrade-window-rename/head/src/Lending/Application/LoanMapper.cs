using Lending.Data;
using Lending.Domain;

namespace Lending.Application;

public sealed record Loan(int Id, string ItemTag, string ItemName, LoanStatus Status, DateTime BorrowedAt, DateTime DueAt);

public static class LoanMapper
{
    public static Loan ToLoan(LoanRow row) => new(
        row.LoanId,
        row.ItemCode,
        row.ItemTitle,
        LoanStatusCodes.FromCode(row.Status),
        row.BorrowedAt,
        row.DueAt);
}
