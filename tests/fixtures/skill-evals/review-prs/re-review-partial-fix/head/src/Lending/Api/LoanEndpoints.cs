using Lending.Application;

namespace Lending.Api;

public sealed record RetireItemRequest(string Reason);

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
            "/items/{itemId:int}/retire",
            async (int itemId, RetireItemRequest request, LoanService loans, CancellationToken cancellationToken) =>
            {
                if (string.IsNullOrWhiteSpace(request.Reason))
                {
                    return Results.BadRequest("A reason is required.");
                }

                await loans.RetireItemAsync(itemId, request.Reason, cancellationToken);
                return Results.NoContent();
            });
    }
}
