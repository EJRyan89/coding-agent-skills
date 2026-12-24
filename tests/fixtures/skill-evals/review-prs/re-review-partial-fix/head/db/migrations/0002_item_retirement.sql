-- Why an item was retired.

IF COL_LENGTH(N'dbo.items', N'retire_reason') IS NULL
    ALTER TABLE dbo.items ADD retire_reason NVARCHAR(200) NOT NULL;
