-- loyalty_tier holds only the accepted values.
SELECT
  DCU.customer_sk,
  DCU.loyalty_tier
FROM
  mart.dim_customer AS DCU
WHERE
  DCU.loyalty_tier NOT IN ('Bronze', 'Silver', 'Gold', 'Platinum', 'Unknown');
