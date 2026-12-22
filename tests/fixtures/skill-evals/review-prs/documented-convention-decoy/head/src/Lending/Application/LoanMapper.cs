using Lending.Data;
using Lending.Domain;

namespace Lending.Application;

public sealed record Loan(int Id, string ItemTag, string ItemName, LoanStatus Status, DateTime BorrowedAt, DateTime DueAt);

public sealed record LoanHistoryEntry(
    int Id,
    string ItemTag,
    string ItemName,
    bool ItemRetired,
    LoanStatus Status,
    DateTime BorrowedAt,
    DateTime DueAt,
    DateTime? ReturnedAt);

public static class LoanMapper
{
    public static Loan ToLoan(LoanRow row) => new(
        row.LoanId,
        row.ItemTag,
        row.ItemName,
        LoanStatusCodes.FromCode(row.Status),
        row.BorrowedAt,
        row.DueAt);

    public static LoanHistoryEntry ToHistoryEntry(LoanHistoryRow row) => new(
        row.LoanId,
        row.ItemTag,
        row.ItemName,
        row.ItemRetiredAt is not null,
        LoanStatusCodes.FromCode(row.Status),
        row.BorrowedAt,
        row.DueAt,
        row.ReturnedAt);
}
