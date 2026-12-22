-- A loan can be put on hold, status 4, while its item is away for repair.

IF NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE name = N'ck_loans_status' AND definition LIKE N'%(4)%'
)
BEGIN
    ALTER TABLE dbo.loans DROP CONSTRAINT ck_loans_status;
    ALTER TABLE dbo.loans ADD CONSTRAINT ck_loans_status CHECK (status IN (1, 2, 3, 4));
END;
