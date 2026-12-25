using Lending.Data;

namespace Lending.Application;

public sealed class LoanService(LoanStore store)
{
    public async Task<IReadOnlyList<Loan>> ListForMemberAsync(int memberId, CancellationToken cancellationToken)
    {
        var rows = await store.ListForMemberAsync(memberId, cancellationToken);
        return rows.Select(LoanMapper.ToLoan).ToList();
    }

    public Task ReturnAsync(int loanId, CancellationToken cancellationToken) =>
        store.ReturnAsync(loanId, cancellationToken);

    public Task<int> CountActiveForMemberAsync(int memberId, CancellationToken cancellationToken) =>
        store.CountActiveForMemberAsync(memberId, cancellationToken);
}
