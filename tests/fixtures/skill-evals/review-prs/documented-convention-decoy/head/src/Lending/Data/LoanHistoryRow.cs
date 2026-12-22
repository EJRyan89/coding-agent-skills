namespace Lending.Data;

// One row of a member's loan history, as dbo.members_loan_history returns it.
public sealed record LoanHistoryRow(
    int LoanId,
    int ItemId,
    string ItemTag,
    string ItemName,
    DateTime? ItemRetiredAt,
    byte Status,
    DateTime BorrowedAt,
    DateTime DueAt,
    DateTime? ReturnedAt);
