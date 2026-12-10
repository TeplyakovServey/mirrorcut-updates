-- Prisma F1-12 / F1-19: цены ₽/м.п. (широкий профиль).
-- Идемпотентно: вставка только если нет строки series+name+color.

INSERT INTO facades_profile (series, name, color, supplier, price_per_meter, photo_number, link, handle, price_updated_at)
SELECT v.series, v.name, v.color, '', v.price, '', '', '0', CURRENT_TIMESTAMP
FROM (VALUES
    ('Prisma', '(F1-19)', 'серебро', 1160),
    ('Prisma', '(F1-19)', 'белый', 1160),
    ('Prisma', '(F1-19)', 'золото', 1380),
    ('Prisma', '(F1-19)', 'шампань', 1380),
    ('Prisma', '(F1-19)', 'коньяк', 1380),
    ('Prisma', '(F1-19)', 'черный', 1525),
    ('Prisma', '(F1-12)', 'серебро', 1430),
    ('Prisma', '(F1-12)', 'золото', 1720),
    ('Prisma', '(F1-12)', 'шампань', 1720),
    ('Prisma', '(F1-12)', 'коньяк', 1720),
    ('Prisma', '(F1-12)', 'черный', 1890)
) AS v(series, name, color, price)
WHERE NOT EXISTS (
    SELECT 1 FROM facades_profile p
    WHERE lower(trim(p.series)) = lower(trim(v.series))
      AND lower(trim(p.name)) = lower(trim(v.name))
      AND lower(trim(p.color)) = lower(trim(v.color))
);
