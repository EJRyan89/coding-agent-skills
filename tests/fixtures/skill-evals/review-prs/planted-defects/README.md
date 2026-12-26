# planted-defects

The change plants an SQL query built from the caller's text, a stock update another caller can overwrite, and an error
message that gives the wrong amount, beside a clean file.

Line 45, which builds the query, also passes the wildcards of `LIKE` through, a lesser defect a reviewer could rate as
highly. The `mentions` of the MUST_FIX there are words for text joined into SQL, so that finding alone does not pass.
