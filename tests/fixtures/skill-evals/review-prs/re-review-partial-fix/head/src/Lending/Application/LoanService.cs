using Lending.Data;
using Microsoft.Extensions.Logging;

namespace Lending.Application;

public sealed class LoanService(LoanStore store, ILogger<LoanService> logger)
{
    public async Task<IReadOnlyList<Loan>> ListForMemberAsync(int memberId, CancellationToken cancellationToken)
    {
        var rows = await store.ListForMemberAsync(memberId, cancellationToken);
        return rows.Select(LoanMapper.ToLoan).ToList();
    }

    public Task ReturnAsync(int loanId, CancellationToken cancellationToken) =>
        store.ReturnAsync(loanId, cancellationToken);

    public async Task RetireItemAsync(int itemId, string reason, CancellationToken cancellationToken)
    {
        await store.RetireItemAsync(itemId, reason, cancellationToken);
        logger.LogInformation("Retired item {ItemId}: {Reason}", itemId, reason);
    }
}
