CREATE OR ALTER PROCEDURE dbo.members_loan_history
    @MemberId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    SELECT l.loan_id, l.item_id, i.tag AS item_tag, i.name AS item_name, i.retired_at AS item_retired_at,
           l.status, l.borrowed_at, l.due_at, l.returned_at
    FROM dbo.loans AS l
    JOIN dbo.items AS i ON i.item_id = l.item_id
    WHERE l.member_id = @MemberId
    ORDER BY l.borrowed_at DESC, l.loan_id DESC;
END;
