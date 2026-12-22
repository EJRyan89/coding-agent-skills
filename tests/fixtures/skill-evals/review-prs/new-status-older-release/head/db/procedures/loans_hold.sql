CREATE OR ALTER PROCEDURE dbo.loans_hold
    @LoanId INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    -- A held loan is not overdue: its due date counts again once the item is back and the loan is returned.
    UPDATE dbo.loans
    SET status = 4
    WHERE loan_id = @LoanId
      AND status IN (1, 3);

    IF @@ROWCOUNT = 0
        THROW 50003, N'No open loan has that id.', 1;
END;
