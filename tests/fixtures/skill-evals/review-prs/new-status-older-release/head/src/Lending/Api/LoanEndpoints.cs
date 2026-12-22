using Lending.Application;

namespace Lending.Api;

public static class LoanEndpoints
{
    public static void MapLoanEndpoints(this IEndpointRouteBuilder routes)
    {
        routes.MapGet(
            "/members/{memberId:int}/loans",
            async (int memberId, LoanService loans, CancellationToken cancellationToken) =>
                Results.Ok(await loans.ListForMemberAsync(memberId, cancellationToken)));

        routes.MapPost(
            "/loans/{loanId:int}/return",
            async (int loanId, LoanService loans, CancellationToken cancellationToken) =>
            {
                await loans.ReturnAsync(loanId, cancellationToken);
                return Results.NoContent();
            });

        routes.MapPost(
            "/loans/{loanId:int}/hold",
            async (int loanId, LoanService loans, CancellationToken cancellationToken) =>
            {
                await loans.HoldAsync(loanId, cancellationToken);
                return Results.NoContent();
            });
    }
}
