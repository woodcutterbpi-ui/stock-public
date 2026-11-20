-- stock_theme schema. No foreign keys: integrity is maintained by the
-- application inside transactions (see db_import.py and future db_store.py).
CREATE DATABASE IF NOT EXISTS stock_theme
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

USE stock_theme;

-- ---------------------------------------------------------------- config
CREATE TABLE IF NOT EXISTS config_version (
  version_id CHAR(8) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  note VARCHAR(255) NOT NULL DEFAULT '',
  PRIMARY KEY (version_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS theme_alias (
  version_id CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  parent VARCHAR(64) NULL DEFAULT NULL,
  alias VARCHAR(64) NOT NULL,
  theme_order INT NOT NULL DEFAULT 0,
  alias_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (version_id, theme, alias),
  KEY idx_version (version_id),
  KEY idx_version_parent (version_id, parent)
) ENGINE=InnoDB;

-- 已有库升级（仅需执行一次）：
-- ALTER TABLE theme_alias
--   ADD COLUMN parent VARCHAR(64) NULL DEFAULT NULL AFTER theme,
--   ADD KEY idx_version_parent (version_id, parent);

CREATE TABLE IF NOT EXISTS stock_mapping (
  version_id CHAR(8) NOT NULL,
  map_key VARCHAR(64) NOT NULL,
  manual_themes JSON NULL,
  excludes JSON NULL,
  PRIMARY KEY (version_id, map_key),
  KEY idx_map_key (map_key)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS root_theme_alias (
  theme VARCHAR(64) NOT NULL,
  parent VARCHAR(64) NULL DEFAULT NULL,
  alias VARCHAR(64) NOT NULL,
  theme_order INT NOT NULL DEFAULT 0,
  alias_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (theme, alias),
  KEY idx_parent (parent)
) ENGINE=InnoDB;

-- 已有库升级（仅需执行一次）：
-- ALTER TABLE root_theme_alias
--   ADD COLUMN parent VARCHAR(64) NULL DEFAULT NULL AFTER theme,
--   ADD KEY idx_parent (parent);

-- Display toggles. A missing row means enabled.
CREATE TABLE IF NOT EXISTS theme_flag (
  version_id CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (version_id, theme)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS root_theme_flag (
  theme VARCHAR(64) NOT NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (theme)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS root_stock_mapping (
  map_key VARCHAR(64) NOT NULL,
  manual_themes JSON NULL,
  excludes JSON NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (map_key)
) ENGINE=InnoDB;

-- ------------------------------------------------------------ daily data
CREATE TABLE IF NOT EXISTS data_batch (
  trade_date CHAR(8) NOT NULL,
  status VARCHAR(16) NOT NULL,
  source VARCHAR(32) NOT NULL,
  config_version VARCHAR(8) NOT NULL,
  generated_at DATETIME NOT NULL,
  stats JSON NULL,
  PRIMARY KEY (trade_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_stock (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  board SMALLINT NOT NULL DEFAULT 1,
  industry VARCHAR(32) NOT NULL DEFAULT '',
  change_pct DOUBLE NULL,
  price DOUBLE NULL,
  amount DOUBLE NULL,
  float_cap DOUBLE NULL,
  total_cap DOUBLE NULL,
  turnover DOUBLE NULL,
  seal_fund DOUBLE NULL,
  first_seal CHAR(8) NOT NULL DEFAULT '',
  last_seal CHAR(8) NOT NULL DEFAULT '',
  break_count SMALLINT NOT NULL DEFAULT 0,
  limit_stat VARCHAR(16) NOT NULL DEFAULT '',
  stat_days SMALLINT NOT NULL DEFAULT 0,
  stat_boards SMALLINT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, code),
  KEY idx_date (trade_date),
  KEY idx_name (name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_stock_concept (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  concept VARCHAR(64) NOT NULL,
  heat INT NOT NULL DEFAULT 0,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, code, concept),
  KEY idx_date (trade_date),
  KEY idx_concept (concept)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_broken_stock (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  industry VARCHAR(32) NOT NULL DEFAULT '',
  change_pct DOUBLE NULL,
  price DOUBLE NULL,
  amount DOUBLE NULL,
  float_cap DOUBLE NULL,
  total_cap DOUBLE NULL,
  turnover DOUBLE NULL,
  first_seal CHAR(8) NOT NULL DEFAULT '',
  break_count SMALLINT NOT NULL DEFAULT 0,
  limit_stat VARCHAR(16) NOT NULL DEFAULT '',
  PRIMARY KEY (trade_date, code),
  KEY idx_date (trade_date),
  KEY idx_name (name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_broken_concept (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  concept VARCHAR(64) NOT NULL,
  heat INT NOT NULL DEFAULT 0,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, code, concept),
  KEY idx_date (trade_date),
  KEY idx_concept (concept)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_stock_theme (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  role_name VARCHAR(16) NOT NULL DEFAULT '',
  matched_concepts TEXT NULL,
  heat INT NOT NULL DEFAULT 0,
  source_name VARCHAR(16) NOT NULL DEFAULT '',
  PRIMARY KEY (trade_date, code, theme),
  KEY idx_date_theme (trade_date, theme),
  KEY idx_theme_date (theme, trade_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_theme_ranking (
  trade_date CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  rank_no SMALLINT NULL,
  board_count INT NOT NULL DEFAULT 0,
  height_sum INT NOT NULL DEFAULT 0,
  max_board SMALLINT NOT NULL DEFAULT 0,
  heat_sum INT NOT NULL DEFAULT 0,
  score DECIMAL(8,2) NULL,
  leaders TEXT NULL,
  history_leaders TEXT NULL,
  yesterday_perf TEXT NULL,
  mids TEXT NULL,
  followers TEXT NULL,
  members TEXT NULL,
  PRIMARY KEY (trade_date, theme),
  KEY idx_date_rank (trade_date, rank_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_theme_history (
  trade_date CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  leader_date CHAR(8) NOT NULL,
  board SMALLINT NOT NULL DEFAULT 0,
  change_pct DOUBLE NULL,
  close_price DOUBLE NULL,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, theme, code, leader_date),
  KEY idx_date_theme (trade_date, theme)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS daily_theme_yesterday (
  trade_date CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  limit_date CHAR(8) NOT NULL,
  board SMALLINT NOT NULL DEFAULT 0,
  change_pct DOUBLE NULL,
  close_price DOUBLE NULL,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, theme, code, limit_date),
  KEY idx_date_theme (trade_date, theme)
) ENGINE=InnoDB;

-- 题材排名「强势股」的人工添加明细；trade_date 为保存调整的交易日，
-- added_date 为该标的首次加入该题材强势股列表的日期（用于展示近三日新增）。
CREATE TABLE IF NOT EXISTS daily_theme_strong_stock (
  trade_date CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  added_date CHAR(8) NOT NULL,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, theme, code),
  KEY idx_theme_added (theme, added_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 题材排名「炸板股」的按题材归类明细（其它题材记为「其它」），
-- 与 daily_broken_stock / daily_broken_concept 同一次批次写入。
CREATE TABLE IF NOT EXISTS daily_theme_broken_stock (
  trade_date CHAR(8) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  break_count SMALLINT NOT NULL DEFAULT 0,
  change_pct DOUBLE NULL,
  item_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, theme, code),
  KEY idx_date_theme (trade_date, theme)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS market_sentiment (
  trade_date CHAR(8) NOT NULL,
  limit_up_count INT NOT NULL DEFAULT 0,
  limit_down_count INT NOT NULL DEFAULT 0,
  break_count INT NOT NULL DEFAULT 0,
  prev_limit_up_count INT NOT NULL DEFAULT 0,
  promotion_count INT NOT NULL DEFAULT 0,
  prev_premium DECIMAL(12,6) NULL,
  positive_ratio DECIMAL(8,4) NULL,
  break_rate DECIMAL(8,4) NULL,
  promotion_rate DECIMAL(8,4) NULL,
  sentiment DECIMAL(8,4) NULL,
  PRIMARY KEY (trade_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS app_setting (
  key_name VARCHAR(64) NOT NULL,
  value TEXT NOT NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (key_name)
) ENGINE=InnoDB;

-- 当日涨跌幅来源：当天首次刷新用东财 ulist 落库昨收，之后按 TickFlow 分时最新价推算。
CREATE TABLE IF NOT EXISTS stock_prev_close (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL DEFAULT '',
  prev_close DOUBLE NULL,
  price DOUBLE NULL,
  change_pct DOUBLE NULL,
  fetched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (trade_date, code),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 当日概念热度缓存：当天首次抓取后冻结，仅补抓新进入涨停/炸板池的代码。
CREATE TABLE IF NOT EXISTS stock_keyword_cache (
  trade_date CHAR(8) NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL DEFAULT '',
  concepts JSON NOT NULL,
  fetched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (trade_date, code),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 东财涨停/炸板池缓存（kind=zt/zb）：定时 15 秒一轮，但池子最多 3 分钟拉一次，
-- 行情层仍由每轮 TickFlow 实时行情更新，避免提高东财接口频率。
CREATE TABLE IF NOT EXISTS stock_pool_cache (
  trade_date CHAR(8) NOT NULL,
  kind VARCHAR(8) NOT NULL,
  payload MEDIUMTEXT NOT NULL,
  fetched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (trade_date, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 盘中题材强度（P0）。只在盘中写入，收盘后 daily_* 仍是权威数据。
CREATE TABLE IF NOT EXISTS intraday_snapshot_meta (
  trade_date CHAR(8) NOT NULL,
  snapshot_ts DATETIME NOT NULL,
  status VARCHAR(16) NOT NULL,
  stock_count INT NOT NULL DEFAULT 0,
  limit_up INT NOT NULL DEFAULT 0,
  broken INT NOT NULL DEFAULT 0,
  break_rate DOUBLE NULL,
  prev_premium DOUBLE NULL,
  prev_positive DOUBLE NULL,
  amount_sum DOUBLE NULL,
  other_count INT NOT NULL DEFAULT 0,
  used_ms INT NOT NULL DEFAULT 0,
  error VARCHAR(255) NULL,
  PRIMARY KEY (trade_date, snapshot_ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intraday_stock_snapshot (
  trade_date CHAR(8) NOT NULL,
  snapshot_ts DATETIME NOT NULL,
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  status TINYINT NOT NULL,
  price DOUBLE NULL,
  change_pct DOUBLE NULL,
  amount DOUBLE NULL,
  float_cap DOUBLE NULL,
  turnover DOUBLE NULL,
  seal_fund DOUBLE NULL,
  first_seal CHAR(8) NOT NULL DEFAULT '',
  last_seal CHAR(8) NOT NULL DEFAULT '',
  break_count SMALLINT NOT NULL DEFAULT 0,
  board SMALLINT NOT NULL DEFAULT 1,
  limit_stat VARCHAR(16) NOT NULL DEFAULT '',
  industry VARCHAR(64) NOT NULL DEFAULT '',
  PRIMARY KEY (trade_date, snapshot_ts, code),
  KEY idx_stock_day (trade_date, code, snapshot_ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intraday_theme_snapshot (
  trade_date CHAR(8) NOT NULL,
  snapshot_ts DATETIME NOT NULL,
  theme VARCHAR(64) NOT NULL,
  attack_score DOUBLE NOT NULL,
  rank_no INT NOT NULL,
  limit_up_count INT NOT NULL,
  new_5m INT NOT NULL DEFAULT 0,
  broken_count INT NOT NULL DEFAULT 0,
  break_rate DOUBLE NULL,
  max_board SMALLINT NOT NULL DEFAULT 1,
  height_sum INT NOT NULL DEFAULT 0,
  seal_fund_sum DOUBLE NOT NULL DEFAULT 0,
  seal_ratio DOUBLE NULL,
  amount_sum DOUBLE NOT NULL DEFAULT 0,
  amount_share DOUBLE NULL,
  prev_premium DOUBLE NULL,
  prev_positive DOUBLE NULL,
  leaders TEXT NULL,
  PRIMARY KEY (trade_date, snapshot_ts, theme),
  KEY idx_theme_day (trade_date, theme, snapshot_ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 每个快照的个股 → 题材归属及匹配热度，供盘中题材排名复用 analyze()。
CREATE TABLE IF NOT EXISTS intraday_stock_theme_snapshot (
  trade_date CHAR(8) NOT NULL,
  snapshot_ts DATETIME NOT NULL,
  code VARCHAR(10) NOT NULL,
  theme VARCHAR(64) NOT NULL,
  heat INT NOT NULL DEFAULT 0,
  PRIMARY KEY (trade_date, snapshot_ts, code, theme),
  KEY idx_theme (trade_date, snapshot_ts, theme, code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 昨日涨停池的非涨停个股盘中行情，用于「昨日涨停表现」与断板名单。
CREATE TABLE IF NOT EXISTS intraday_watch_quote (
  trade_date CHAR(8) NOT NULL,
  snapshot_ts DATETIME NOT NULL,
  code VARCHAR(10) NOT NULL,
  change_pct DOUBLE NULL,
  price DOUBLE NULL,
  PRIMARY KEY (trade_date, snapshot_ts, code),
  KEY idx_code (trade_date, code, snapshot_ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---- 我的自选（全站共享）------------------------------------------
-- 分组；恰有一个 is_default=1 的默认分组，未选分组的新增落到它上面。
CREATE TABLE IF NOT EXISTS watch_group (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name VARCHAR(64) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  is_default TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_watch_group_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 自选标的；存在于本表即表示“在自选里”，允许不属于任何分组。
CREATE TABLE IF NOT EXISTS watch_stock (
  code VARCHAR(10) NOT NULL,
  name VARCHAR(64) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 已有库升级（仅需执行一次）：
-- ALTER TABLE watch_stock ADD COLUMN sort_order INT NOT NULL DEFAULT 0 AFTER name;

-- 标的与分组的多对多关系；删除分组只清本表。
-- sort_order 是组内显示顺序，与 watch_stock.sort_order 的全局顺序互不影响。
CREATE TABLE IF NOT EXISTS watch_group_stock (
  group_id INT UNSIGNED NOT NULL,
  code VARCHAR(10) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (group_id, code),
  KEY idx_watch_group_stock_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 已有库升级（仅需执行一次）：
-- ALTER TABLE watch_group_stock ADD COLUMN sort_order INT NOT NULL DEFAULT 0 AFTER code;
-- UPDATE watch_group_stock gs JOIN watch_stock s ON s.code = gs.code
--    SET gs.sort_order = s.sort_order;

INSERT INTO watch_group (name, sort_order, is_default)
SELECT '默认分组', 0, 1 FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM watch_group WHERE is_default = 1);

-- ---- 本地页面账号（users.py，无外键）-------------------------------
-- 密码为 PBKDF2-SHA256 加盐哈希；登录令牌只存 SHA-256 摘要。
CREATE TABLE IF NOT EXISTS app_user (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  username VARCHAR(64) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  is_admin TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_login_at DATETIME NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_app_user_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 已有库升级到管理员角色（仅需执行一次；也可用 users.py migrate）：
-- ALTER TABLE app_user ADD COLUMN is_admin TINYINT(1) NOT NULL DEFAULT 0 AFTER is_active;
-- 升级后执行一次角色引导（否则没有任何账号可写）：
-- python3 users.py set-admin --username <现有账号>

CREATE TABLE IF NOT EXISTS app_session (
  token_hash CHAR(64) NOT NULL,
  user_id INT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at DATETIME NOT NULL,
  PRIMARY KEY (token_hash),
  KEY idx_app_session_user (user_id),
  KEY idx_app_session_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
