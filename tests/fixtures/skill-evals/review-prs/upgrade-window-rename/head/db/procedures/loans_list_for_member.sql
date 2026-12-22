CREATE OR ALTER PROCEDURE dbo.loans_list_for_member
    @MemberId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    SELECT l.loan_id, l.item_id, i.tag AS item_code, i.name AS item_title, l.status, l.borrowed_at, l.due_at
    FROM dbo.loans AS l
    JOIN dbo.items AS i ON i.item_id = l.item_id
    WHERE l.member_id = @MemberId
      AND i.retired_at IS NULL
    ORDER BY l.borrowed_at DESC, l.loan_id DESC;
END;
