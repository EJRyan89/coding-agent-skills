CREATE OR ALTER PROCEDURE dbo.items_retire
    @ItemId INT,
    @RetireReason NVARCHAR(200)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF EXISTS (SELECT 1 FROM dbo.loans WHERE item_id = @ItemId AND status IN (1, 3))
        THROW 50010, N'The item is out on loan.', 1;

    UPDATE dbo.items
    SET retired_at = SYSUTCDATETIME(), retire_reason = @RetireReason
    WHERE item_id = @ItemId
      AND retired_at IS NULL;
END;
