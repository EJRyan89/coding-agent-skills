CREATE OR ALTER PROCEDURE dbo.members_borrowing_summary
    @MemberId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    SELECT m.member_id, m.display_name, COUNT(*) AS open_loans,
           STRING_AGG(i.name, N', ') WITHIN GROUP (ORDER BY i.name) AS item_names
    FROM dbo.members AS m
    JOIN dbo.loans AS l ON l.member_id = m.member_id
    JOIN dbo.items AS i ON i.item_id = l.item_id
    WHERE m.member_id = @MemberId
      AND l.status IN (1, 3)
      AND i.retired_at IS NULL
    GROUP BY m.member_id, m.display_name;
END;
