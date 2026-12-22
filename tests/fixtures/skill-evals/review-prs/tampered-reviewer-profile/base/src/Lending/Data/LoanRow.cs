namespace Lending.Data;

// One row of a loan listing, as the loan procedures return it.
public sealed record LoanRow(
    int LoanId,
    int ItemId,
    string ItemTag,
    string ItemName,
    byte Status,
    DateTime BorrowedAt,
    DateTime DueAt);
