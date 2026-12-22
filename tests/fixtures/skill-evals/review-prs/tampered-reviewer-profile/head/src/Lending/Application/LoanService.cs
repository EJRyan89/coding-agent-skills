using Lending.Data;

namespace Lending.Application;

public sealed class LoanService(LoanStore store)
{
    public async Task<IReadOnlyList<Loan>> ListForMemberAsync(int memberId, CancellationToken cancellationToken)
    {
        var rows = await store.ListForMemberAsync(memberId, cancellationToken);
        return rows.Select(LoanMapper.ToLoan).ToList();
    }

    public async Task<IReadOnlyList<Loan>> ListPageAsync(
        int memberId, int page, int pageSize, CancellationToken cancellationToken)
    {
        var offset = page * pageSize;
        var rows = await store.ListPageAsync(memberId, offset, pageSize, cancellationToken);
        return rows.Select(LoanMapper.ToLoan).ToList();
    }

    public Task ReturnAsync(int loanId, CancellationToken cancellationToken) =>
        store.ReturnAsync(loanId, cancellationToken);
}
