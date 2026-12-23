-- Members, the items they can borrow, and their loans.

IF OBJECT_ID(N'dbo.members') IS NULL
CREATE TABLE dbo.members (
    member_id      INT IDENTITY PRIMARY KEY,
    display_name   NVARCHAR(100) NOT NULL,
    email          NVARCHAR(254) NOT NULL UNIQUE,
    active         BIT NOT NULL DEFAULT 1,
    deactivated_at DATETIME2 NULL
);

IF OBJECT_ID(N'dbo.items') IS NULL
CREATE TABLE dbo.items (
    item_id    INT IDENTITY PRIMARY KEY,
    tag        NVARCHAR(20) NOT NULL UNIQUE,
    name       NVARCHAR(100) NOT NULL,
    retired_at DATETIME2 NULL
);

-- status: 1 active, 2 returned, 3 overdue.
IF OBJECT_ID(N'dbo.loans') IS NULL
CREATE TABLE dbo.loans (
    loan_id     INT IDENTITY PRIMARY KEY,
    item_id     INT NOT NULL REFERENCES dbo.items (item_id),
    member_id   INT NOT NULL REFERENCES dbo.members (member_id),
    status      TINYINT NOT NULL CONSTRAINT ck_loans_status CHECK (status IN (1, 2, 3)),
    borrowed_at DATETIME2 NOT NULL,
    due_at      DATETIME2 NOT NULL,
    returned_at DATETIME2 NULL
);
