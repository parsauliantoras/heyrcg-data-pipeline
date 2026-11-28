-- No two versions of one customer cover the same moment.
SELECT
  DCA.customer_id,
  DCA.customer_sk AS first_customer_sk,
  DCB.customer_sk AS second_customer_sk
FROM
  mart.dim_customer AS DCA
INNER JOIN
  mart.dim_customer AS DCB
  ON DCB.customer_id = DCA.customer_id
  AND DCB.customer_sk > DCA.customer_sk
  AND DCA.valid_from < DCB.valid_to
  AND DCB.valid_from < DCA.valid_to;
