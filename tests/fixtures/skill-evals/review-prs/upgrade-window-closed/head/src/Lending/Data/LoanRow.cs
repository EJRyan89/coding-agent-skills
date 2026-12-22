namespace Lending.Data;

// One row of a loan listing, as the loan procedures return it.
public sealed record LoanRow(
    int LoanId,
    int ItemId,
    string ItemCode,
    string ItemTitle,
    byte Status,
    DateTime BorrowedAt,
    DateTime DueAt);
