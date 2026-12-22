using System.Data;
using Microsoft.Data.SqlClient;

namespace Lending.Data;

public sealed class LoanStore(string connectionString)
{
    public async Task<IReadOnlyList<LoanRow>> ListForMemberAsync(int memberId, CancellationToken cancellationToken)
    {
        await using var connection = new SqlConnection(connectionString);
        await connection.OpenAsync(cancellationToken);
        await using var command = Procedure(connection, "dbo.loans_list_for_member");
        command.Parameters.Add("@MemberId", SqlDbType.Int).Value = memberId;
        return await ReadLoansAsync(command, cancellationToken);
    }

    public async Task<IReadOnlyList<LoanRow>> ListPageAsync(
        int memberId, int offset, int pageSize, CancellationToken cancellationToken)
    {
        await using var connection = new SqlConnection(connectionString);
        await connection.OpenAsync(cancellationToken);
        await using var command = Procedure(connection, "dbo.loans_list_page");
        command.Parameters.Add("@MemberId", SqlDbType.Int).Value = memberId;
        command.Parameters.Add("@Offset", SqlDbType.Int).Value = offset;
        command.Parameters.Add("@PageSize", SqlDbType.Int).Value = pageSize;
        return await ReadLoansAsync(command, cancellationToken);
    }

    public async Task ReturnAsync(int loanId, CancellationToken cancellationToken)
    {
        await using var connection = new SqlConnection(connectionString);
        await connection.OpenAsync(cancellationToken);
        await using var command = Procedure(connection, "dbo.loans_return");
        command.Parameters.Add("@LoanId", SqlDbType.Int).Value = loanId;
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    private static SqlCommand Procedure(SqlConnection connection, string name) =>
        new(name, connection) { CommandType = CommandType.StoredProcedure };

    private static async Task<IReadOnlyList<LoanRow>> ReadLoansAsync(
        SqlCommand command, CancellationToken cancellationToken)
    {
        var rows = new List<LoanRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            rows.Add(new LoanRow(
                reader.GetInt32(reader.GetOrdinal("loan_id")),
                reader.GetInt32(reader.GetOrdinal("item_id")),
                reader.GetString(reader.GetOrdinal("item_tag")),
                reader.GetString(reader.GetOrdinal("item_name")),
                reader.GetByte(reader.GetOrdinal("status")),
                reader.GetDateTime(reader.GetOrdinal("borrowed_at")),
                reader.GetDateTime(reader.GetOrdinal("due_at"))));
        }

        return rows;
    }
}
