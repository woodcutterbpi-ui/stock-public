-- 一次性迁移：题材别名表从「一行一个别名」改为「一行一个题材 + aliases JSON」。
-- 生产库的 stock_app 账号没有 DDL 权限，必须用具备 DDL 的账号执行，例如：
--   sudo mysql stock_theme < theme/migrate_alias_json.sql
-- 或： mysql -u root -p stock_theme < theme/migrate_alias_json.sql
--
-- 迁移保留旧表为 *_bak_json，验证无误后再手动 DROP。脚本不可重复执行
-- （第二次执行会因 alias 列已不存在而失败，且不会破坏已迁移的数据）。
SET SESSION group_concat_max_len = 1000000;

DROP TABLE IF EXISTS theme_alias_v2;
DROP TABLE IF EXISTS root_theme_alias_v2;

CREATE TABLE theme_alias_v2 (
  version_id CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  parent VARCHAR(64) NULL DEFAULT NULL,
  aliases JSON NOT NULL,
  theme_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (version_id, theme),
  KEY idx_version (version_id),
  KEY idx_version_parent (version_id, parent)
) ENGINE=InnoDB;

INSERT INTO theme_alias_v2 (version_id, theme, parent, aliases, theme_order)
SELECT
  version_id,
  theme,
  ANY_VALUE(parent),
  CAST(
    CONCAT(
      '[',
      GROUP_CONCAT(JSON_QUOTE(alias) ORDER BY alias_order, alias SEPARATOR ','),
      ']'
    ) AS JSON
  ),
  MIN(theme_order)
FROM theme_alias
GROUP BY version_id, theme;

CREATE TABLE root_theme_alias_v2 (
  theme VARCHAR(64) NOT NULL,
  parent VARCHAR(64) NULL DEFAULT NULL,
  aliases JSON NOT NULL,
  theme_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (theme),
  KEY idx_parent (parent)
) ENGINE=InnoDB;

INSERT INTO root_theme_alias_v2 (theme, parent, aliases, theme_order)
SELECT
  theme,
  ANY_VALUE(parent),
  CAST(
    CONCAT(
      '[',
      GROUP_CONCAT(JSON_QUOTE(alias) ORDER BY alias_order, alias SEPARATOR ','),
      ']'
    ) AS JSON
  ),
  MIN(theme_order)
FROM root_theme_alias
GROUP BY theme;

RENAME TABLE
  theme_alias TO theme_alias_bak_json,
  theme_alias_v2 TO theme_alias,
  root_theme_alias TO root_theme_alias_bak_json,
  root_theme_alias_v2 TO root_theme_alias;
