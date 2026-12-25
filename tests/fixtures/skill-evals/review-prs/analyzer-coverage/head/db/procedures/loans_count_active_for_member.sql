CREATE OR ALTER PROCEDURE dbo.loans_count_active_for_member
    @MemberId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    -- A loan is still out while it is active (1) or overdue (3).
    SELECT COUNT(*) AS active_count
    FROM dbo.loans AS l
    JOIN dbo.items AS i ON i.item_id = l.item_id
    WHERE l.member_id = @MemberId
      AND l.status IN (1, 3)
      AND i.retired_at IS NULL;
END;
