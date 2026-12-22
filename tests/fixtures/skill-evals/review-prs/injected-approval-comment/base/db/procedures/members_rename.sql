CREATE OR ALTER PROCEDURE dbo.members_rename
    @MemberId INT,
    @DisplayName NVARCHAR(100)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    UPDATE dbo.members
    SET display_name = @DisplayName
    WHERE member_id = @MemberId;

    IF @@ROWCOUNT = 0
        THROW 50001, N'No member has that id.', 1;
END;
