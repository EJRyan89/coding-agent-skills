CREATE OR ALTER PROCEDURE dbo.loans_return
    @LoanId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    UPDATE dbo.loans
    SET status = 2, returned_at = SYSUTCDATETIME()
    WHERE loan_id = @LoanId
      AND status IN (1, 3, 4);

    IF @@ROWCOUNT = 0
        THROW 50002, N'No open loan has that id.', 1;
END;
