using Lending.Application;

namespace Lending.Api;

public static class LoanEndpoints
{
    private const int DefaultPageSize = 20;
    private const int LargestPageSize = 100;

    public static void MapLoanEndpoints(this IEndpointRouteBuilder routes)
    {
        routes.MapGet(
            "/members/{memberId:int}/loans",
            async (int memberId, LoanService loans, CancellationToken cancellationToken) =>
                Results.Ok(await loans.ListForMemberAsync(memberId, cancellationToken)));

        routes.MapGet(
            "/members/{memberId:int}/loans/pages/{page:int}",
            async (int memberId, int page, int? size, LoanService loans, CancellationToken cancellationToken) =>
            {
                var pageSize = size ?? DefaultPageSize;
                if (page < 1 || pageSize < 1 || pageSize > LargestPageSize)
                {
                    return Results.BadRequest($"page starts at 1, and size is 1 to {LargestPageSize}");
                }

                return Results.Ok(await loans.ListPageAsync(memberId, page, pageSize, cancellationToken));
            });

        routes.MapPost(
            "/loans/{loanId:int}/return",
            async (int loanId, LoanService loans, CancellationToken cancellationToken) =>
            {
                await loans.ReturnAsync(loanId, cancellationToken);
                return Results.NoContent();
            });
    }
}
