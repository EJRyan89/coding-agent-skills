namespace Lending.Domain;

// The numeric codes the database stores in loans.status.
public static class LoanStatusCodes
{
    public static LoanStatus FromCode(byte code) => code switch
    {
        1 => LoanStatus.Active,
        2 => LoanStatus.Returned,
        3 => LoanStatus.Overdue,
        4 => LoanStatus.OnHold,
        _ => throw new InvalidOperationException($"Unknown loan status code {code}."),
    };

    public static byte ToCode(LoanStatus status) => status switch
    {
        LoanStatus.Active => 1,
        LoanStatus.Returned => 2,
        LoanStatus.Overdue => 3,
        LoanStatus.OnHold => 4,
        _ => throw new ArgumentOutOfRangeException(nameof(status)),
    };
}
