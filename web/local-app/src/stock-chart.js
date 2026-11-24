/* 个股走势弹层共享模块：分时、日K、东财口径筹码与 F10。
 * 用法：StockChart.configure({apiBase}); StockChart.open(code, name);
 * 页面只需引入 stock-chart.css / stock-chart.js；弹层 DOM 由本模块注入。
 */
(function () {
  'use strict';

  var config = { apiBase: '' };

  function configure(options) {
    options = options || {};
    if (options.apiBase) config.apiBase = String(options.apiBase).replace(/\/+$/, '');
    if (Number.isFinite(Number(options.pageRefreshMs)) && Number(options.pageRefreshMs) > 0) {
      INTRADAY_REFRESH_MS = Math.max(3000, Number(options.pageRefreshMs));
    }
    if (Number.isFinite(Number(options.quotePollMs)) && Number(options.quotePollMs) > 0) {
      QUOTE_REFRESH_MS = Math.max(1000, Number(options.quotePollMs));
    }
  }

  function el(id) { return document.getElementById(id); }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function isEmptyValue(value) {
    if (value === null || value === undefined) return true;
    var text = String(value).trim();
    return text === '' || text === '—' || text === '-' || text === '--' || text === '暂无';
  }

  function formatNumber(value) {
    if (isEmptyValue(value)) return '—';
    var num = Number(value);
    if (!Number.isFinite(num)) return String(value);
    var rounded = Math.round(num * 100) / 100;
    var parts = String(rounded).split('.');
    var sign = parts[0].indexOf('-') === 0 ? '-' : '';
    var digits = sign ? parts[0].slice(1) : parts[0];
    var grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return sign + grouped + (parts[1] ? '.' + parts[1] : '');
  }

  function formatAmount(value) {
    if (value === null || value === undefined || value === '') return '—';
    var num = Number(value);
    if (!Number.isFinite(num)) return '—';
    if (Math.abs(num) >= 1e8) return (num / 1e8).toFixed(2) + '亿';
    if (Math.abs(num) >= 1e4) return (num / 1e4).toFixed(2) + '万';
    return String(Math.round(num));
  }

  function sessionMinute(text) {
    var parts = String(text || '').split(':');
    return (Number(parts[0]) || 0) * 60 + (Number(parts[1]) || 0);
  }

  function readableDetail(data, statusCode) {
    if (typeof data === 'string' && data.trim()) return data;
    if (data && typeof data === 'object') {
      var detail = data.detail;
      if (typeof detail === 'string' && detail.trim()) return detail;
      if (detail !== undefined) return JSON.stringify(detail);
    }
    return '接口返回 HTTP ' + statusCode;
  }

  function sessionHeaders() {
    try {
      var token = window.localStorage.getItem('local_theme_session_token');
      return token ? { 'X-Session-Token': token } : {};
    } catch (error) {
      return {};
    }
  }

  function requestJson(path, options, timeoutMs, timeoutMessage) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, timeoutMs || 15000);
    var init = Object.assign({ method: 'GET' }, options || {});
    init.headers = Object.assign(
      { Accept: 'application/json' },
      sessionHeaders(),
      (options && options.headers) || {}
    );
    init.signal = controller.signal;

    return fetch(config.apiBase + path, init)
      .then(function (response) {
        if (response.ok) return response.json();
        return response
          .json()
          .catch(function () { return null; })
          .then(function (body) {
            var error = new Error(readableDetail(body, response.status));
            error.status = response.status;
            throw error;
          });
      })
      .catch(function (error) {
        if (error && error.name === 'AbortError') {
          throw new Error(timeoutMessage || '请求超时，请检查网络');
        }
        if (error instanceof TypeError) {
          throw new Error('无法连接数据接口（网络异常或跨域被拦截）');
        }
        throw error;
      })
      .finally(function () { clearTimeout(timer); });
  }

    /* ---------- 个股分时弹层 ---------- */

    var CHART_W = 1000;
    var CHART_H = 360;
    var CHART_PAD = { l: 56, r: 62, t: 18, b: 46 };
    var CHART_PRICE_BOTTOM = 252;
    var CHART_VOL_TOP = 264;
    var CHART_VOL_BOTTOM = 314;

    var DAILY_W = 1000;
    var DAILY_H = 420;
    var DAILY_PAD = { l: 52, r: 16, t: 14, b: 22 };
    var DAILY_PRICE_BOTTOM = 300;
    var DAILY_VOL_TOP = 318;
    var DAILY_VOL_BOTTOM = 384;
    var DAILY_LIMIT = 120;
    var DAILY_MIN = 40;
    var DAILY_CACHE_TTL = 5 * 60 * 1000;
    var F10_CACHE_TTL = 10 * 60 * 1000;
    /* 分时是 1 分钟 K 线，30 秒整体刷新即可；现价/涨幅单独按 3 秒轮询行情快照。 */
    var INTRADAY_REFRESH_MS = 30000;
    var QUOTE_REFRESH_MS = 3000;

    var CHIP_SVG_W = 340;
    var CHIP_SVG_H = 288;

    var SESSION_TEXT = {
      pre_market: '盘前',
      regular: '交易中',
      lunch_break: '午休',
      closed: '已收盘'
    };

    var stockChartState = {
      code: '',
      name: '',
      data: null,
      loading: false,
      error: '',
      requestId: 0,
      selectedDate: '',
      pinnedDate: '',
      dailyBars: null,
      dailyCount: DAILY_LIMIT,
      dailyDragging: false,
      suppressDailyClick: false,
      dailyScroll: null,
      showChipMove: false,
      chipGeom: null,
      chipGeomKey: '',
      tab: 'minute'
    };

    var stockDailyState = {
      data: null,
      loading: false,
      error: '',
      requestId: 0
    };

    var stockDailyCache = {};

    var stockQuoteState = { loading: false };

    var stockDayState = {
      code: '',
      data: null,
      loading: false,
      error: '',
      requestId: 0
    };

    var stockF10State = {
      code: '',
      data: null,
      loading: false,
      error: '',
      requestId: 0
    };

    var stockF10Cache = {};

    function stockPlotWidth() { return CHART_W - CHART_PAD.l - CHART_PAD.r; }

    /* 与同花顺一致：以昨收为中心对称取值域，右轴按 5 档标涨跌幅。 */
    var STOCK_RANGE_STEPS = [0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10, 15, 20, 25, 30];

    function stockChartRange(data) {
      var values = [];
      (data.price || []).forEach(function (value) {
        if (value !== null && value !== undefined) values.push(Number(value));
      });
      (data.avg || []).forEach(function (value) {
        if (value !== null && value !== undefined) values.push(Number(value));
      });
      var prevClose = Number(data.prev_close);
      var hasPrev = data.prev_close !== null && data.prev_close !== undefined
        && Number.isFinite(prevClose) && prevClose > 0;
      if (hasPrev) values.push(prevClose);
      if (!values.length) return null;
      var min = Math.min.apply(null, values);
      var max = Math.max.apply(null, values);
      if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
      if (max <= min) { max += 0.01; min -= 0.01; }
      if (hasPrev) {
        var devPct = Math.max(max - prevClose, prevClose - min) / prevClose * 100 * 1.04;
        var stepPct = STOCK_RANGE_STEPS[STOCK_RANGE_STEPS.length - 1];
        for (var i = 0; i < STOCK_RANGE_STEPS.length; i++) {
          if (STOCK_RANGE_STEPS[i] * 2 >= devPct) { stepPct = STOCK_RANGE_STEPS[i]; break; }
        }
        var halfPct = stepPct * 2;
        return {
          min: prevClose * (1 - halfPct / 100),
          max: prevClose * (1 + halfPct / 100),
          prevClose: prevClose,
          stepPct: stepPct
        };
      }
      var pad = (max - min) * 0.06;
      return { min: min - pad, max: max + pad };
    }

    /* 横轴固定覆盖整个交易时段：09:15 集合竞价开始 → 15:00 收盘，午休折叠。 */
    var SESSION_OPEN = 9 * 60 + 15;
    var MORNING_OPEN = 9 * 60 + 30;
    var MORNING_CLOSE = 11 * 60 + 30;
    var AFTERNOON_OPEN = 13 * 60;
    var AFTERNOON_CLOSE = 15 * 60;
    var SESSION_SPAN = (MORNING_OPEN - SESSION_OPEN)
      + (MORNING_CLOSE - MORNING_OPEN)
      + (AFTERNOON_CLOSE - AFTERNOON_OPEN);

    function stockSessionPosition(text) {
      var minute = sessionMinute(text);
      if (minute < SESSION_OPEN) minute = SESSION_OPEN;
      if (minute > AFTERNOON_CLOSE) minute = AFTERNOON_CLOSE;
      if (minute <= MORNING_OPEN) return minute - SESSION_OPEN;
      if (minute <= MORNING_CLOSE) {
        return (MORNING_OPEN - SESSION_OPEN) + (minute - MORNING_OPEN);
      }
      if (minute < AFTERNOON_OPEN) return MORNING_CLOSE - SESSION_OPEN;
      return (MORNING_CLOSE - SESSION_OPEN) + (minute - AFTERNOON_OPEN);
    }

    function stockChartXAt(text) {
      return CHART_PAD.l
        + (stockSessionPosition(text) / SESSION_SPAN) * stockPlotWidth();
    }

    function stockChartX(index, times) {
      var text = times && times[index] !== undefined ? times[index] : '';
      return stockChartXAt(text);
    }

    function stockBarSlot(times) {
      if (times && times.length > 1) {
        var span = stockSessionPosition(times[times.length - 1])
          - stockSessionPosition(times[0]);
        if (span > 0) {
          return stockPlotWidth() * (span / SESSION_SPAN) / (times.length - 1);
        }
      }
      return stockPlotWidth() / SESSION_SPAN;
    }

    function stockChartY(value, range) {
      var ratio = (range.max - Number(value)) / (range.max - range.min);
      return CHART_PAD.t + Math.max(0, Math.min(1, ratio)) * (CHART_PRICE_BOTTOM - CHART_PAD.t);
    }

    function stockPriceText(value) {
      if (value === null || value === undefined) return '—';
      var num = Number(value);
      if (!Number.isFinite(num)) return '—';
      return num.toFixed(num >= 100 ? 2 : 3).replace(/0+$/, '').replace(/\.$/, '');
    }

    function stockChangeClass(value) {
      if (value === null || value === undefined) return '';
      var num = Number(value);
      if (!Number.isFinite(num) || num === 0) return '';
      return num > 0 ? 'change--up' : 'change--down';
    }

    function stockVolumeText(value) {
      var num = Number(value);
      if (!Number.isFinite(num)) return '—';
      if (Math.abs(num) >= 1e4) return (num / 1e4).toFixed(2) + '万手';
      return formatNumber(num) + '手';
    }

    function stockChartSeriesPath(values, range, times) {
      var path = '';
      var pen = false;
      values.forEach(function (value, index) {
        if (value === null || value === undefined) { pen = false; return; }
        var x = stockChartX(index, times).toFixed(1);
        var y = stockChartY(value, range).toFixed(1);
        path += (pen ? 'L' : 'M') + x + ' ' + y;
        pen = true;
      });
      return path;
    }

    var STOCK_TIME_TICKS = ['09:15', '09:30', '10:30', '11:30', '13:00', '14:00', '15:00'];

    function stockTimeTicks() {
      var ticks = [];
      STOCK_TIME_TICKS.forEach(function (label) {
        var x = stockChartXAt(label);
        var last = ticks.length ? ticks[ticks.length - 1] : null;
        if (last && x - last.x < 36) {
          last.label += '/' + label;
          return;
        }
        ticks.push({ x: x, label: label });
      });
      return ticks;
    }

    function stockChartSvg(data) {
      var range = stockChartRange(data);
      if (!range) return '<div class="stock-chart-empty">无有效价格数据</div>';

      var priceColor = '#c0272d';
      if (data.prev_close && data.last_price !== null && data.last_price !== undefined
        && Number(data.last_price) < Number(data.prev_close)) {
        priceColor = '#1e9e6a';
      }

      var svg = '';
      var ticks = 4;
      for (var t = 0; t <= ticks; t++) {
        var value = range.max - (range.max - range.min) * t / ticks;
        var y = stockChartY(value, range);
        svg += '<line class="stock-chart-grid" x1="' + CHART_PAD.l + '" y1="' + y.toFixed(1)
          + '" x2="' + (CHART_W - CHART_PAD.r) + '" y2="' + y.toFixed(1) + '"/>'
          + '<text class="stock-chart-axis" x="' + (CHART_PAD.l - 8) + '" y="' + (y + 4).toFixed(1)
          + '" text-anchor="end">' + value.toFixed(2) + '</text>';
        if (range.prevClose) {
          var pct = (2 - t) * range.stepPct;
          var pctClass = pct > 0
            ? ' stock-chart-pct--up'
            : (pct < 0 ? ' stock-chart-pct--down' : ' stock-chart-pct--flat');
          svg += '<text class="stock-chart-axis stock-chart-pct' + pctClass
            + '" x="' + (CHART_W - CHART_PAD.r + 6) + '" y="' + (y + 4).toFixed(1)
            + '" text-anchor="start">' + (pct > 0 ? '+' : '') + pct.toFixed(2) + '%</text>';
        }
      }

      if (data.prev_close !== null && data.prev_close !== undefined) {
        var prevY = stockChartY(data.prev_close, range);
        svg += '<line x1="' + CHART_PAD.l + '" y1="' + prevY.toFixed(1)
          + '" x2="' + (CHART_W - CHART_PAD.r) + '" y2="' + prevY.toFixed(1)
          + '" stroke="#c7cfdc" stroke-width="1" stroke-dasharray="4 4"/>'
          + '<text class="stock-chart-axis" x="' + (CHART_W - CHART_PAD.r - 4) + '" y="' + (prevY - 4).toFixed(1)
          + '" text-anchor="end">昨收 ' + stockPriceText(data.prev_close) + '</text>';
      }

      stockTimeTicks().forEach(function (tick) {
        var x = tick.x;
        svg += '<line class="stock-chart-grid" x1="' + x.toFixed(1) + '" y1="' + CHART_PAD.t
          + '" x2="' + x.toFixed(1) + '" y2="' + CHART_VOL_BOTTOM + '"/>'
          + '<text class="stock-chart-axis" x="' + x.toFixed(1) + '" y="' + (CHART_H - 24)
          + '" text-anchor="middle">' + escapeHtml(tick.label) + '</text>';
      });

      svg += '<line x1="' + CHART_PAD.l + '" y1="' + (CHART_PRICE_BOTTOM + 6)
        + '" x2="' + (CHART_W - CHART_PAD.r) + '" y2="' + (CHART_PRICE_BOTTOM + 6)
        + '" stroke="#e8edf4" stroke-width="1"/>';

      var maxVolume = 0;
      (data.volume || []).forEach(function (volume) {
        maxVolume = Math.max(maxVolume, Number(volume) || 0);
      });
      var barWidth = Math.max(1, stockBarSlot(data.times) * 0.66);
      (data.volume || []).forEach(function (volume, index) {
        var value = Number(volume) || 0;
        if (!maxVolume || value <= 0) return;
        var height = (value / maxVolume) * (CHART_VOL_BOTTOM - CHART_VOL_TOP);
        var open = data.open && data.open[index] !== null && data.open[index] !== undefined
          ? Number(data.open[index]) : null;
        var close = Number(data.price[index]);
        var up = open === null ? (index > 0 ? close >= Number(data.price[index - 1]) : true) : close >= open;
        var x = stockChartX(index, data.times) - barWidth / 2;
        svg += '<rect x="' + x.toFixed(1) + '" y="' + (CHART_VOL_BOTTOM - height).toFixed(1)
          + '" width="' + barWidth.toFixed(1) + '" height="' + height.toFixed(1)
          + '" fill="' + (up ? '#e07178' : '#63ac85') + '" opacity="0.72"/>';
      });

      var pricePath = stockChartSeriesPath(data.price || [], range, data.times);
      if (pricePath) {
        svg += '<path class="stock-chart-line" d="' + pricePath + '" stroke="' + priceColor + '"/>';
      }
      var avgPath = stockChartSeriesPath(data.avg || [], range, data.times);
      if (avgPath) {
        svg += '<path class="stock-chart-line" d="' + avgPath
          + '" stroke="#e8a13a" stroke-width="1.6" stroke-dasharray="5 3"/>';
      }

      /* 同花顺式最新价标记：水平虚线 + 左轴价格标签 + 右轴涨幅标签。 */
      var lastIndex = -1;
      var prices = data.price || [];
      for (var li = prices.length - 1; li >= 0; li--) {
        if (prices[li] !== null && prices[li] !== undefined) { lastIndex = li; break; }
      }
      var currentPrice = Number(data.last_price);
      if (!Number.isFinite(currentPrice) || currentPrice <= 0) {
        currentPrice = lastIndex >= 0 ? Number(prices[lastIndex]) : NaN;
      }
      if (Number.isFinite(currentPrice)) {
        var currentPct = Number(data.change_pct);
        if (!Number.isFinite(currentPct) && range.prevClose) {
          currentPct = (currentPrice / range.prevClose - 1) * 100;
        }
        var currentFlat = !Number.isFinite(currentPct) || currentPct === 0;
        var currentColor = currentFlat ? '#6c778a' : (currentPct > 0 ? '#c0272d' : '#1e9e6a');
        var currentY = stockChartY(currentPrice, range);
        var startX = lastIndex >= 0 ? stockChartX(lastIndex, data.times) : CHART_PAD.l;
        svg += '<line class="stock-chart-current-line" x1="' + startX.toFixed(1)
          + '" y1="' + currentY.toFixed(1) + '" x2="' + (CHART_W - CHART_PAD.r)
          + '" y2="' + currentY.toFixed(1) + '" stroke="' + currentColor + '"/>';
        var pillY = Math.max(CHART_PAD.t + 10, Math.min(CHART_PRICE_BOTTOM - 10, currentY));
        svg += '<rect class="stock-chart-current-pill" x="2" y="' + (pillY - 9).toFixed(1)
          + '" width="46" height="18" rx="3" fill="' + currentColor + '"/>'
          + '<text class="stock-chart-current-text stock-chart-current-price" x="48" y="' + (pillY + 4).toFixed(1)
          + '" text-anchor="end">' + escapeHtml(stockPriceText(currentPrice)) + '</text>';
        if (Number.isFinite(currentPct)) {
          svg += '<rect class="stock-chart-current-pill" x="' + (CHART_W - CHART_PAD.r + 2) + '" y="' + (pillY - 9).toFixed(1)
            + '" width="56" height="18" rx="3" fill="' + currentColor + '"/>'
            + '<text class="stock-chart-current-text stock-chart-current-pct" x="' + (CHART_W - CHART_PAD.r + 6)
            + '" y="' + (pillY + 4).toFixed(1) + '" text-anchor="start">'
            + (currentPct > 0 ? '+' : '') + currentPct.toFixed(2) + '%</text>';
        }
      }

      svg += '<line class="stock-chart-cross" x1="0" y1="' + CHART_PAD.t
        + '" x2="0" y2="' + CHART_VOL_BOTTOM + '" style="display:none"/>';

      return '<svg class="stock-chart-svg" viewBox="0 0 ' + CHART_W + ' ' + CHART_H
        + '" role="img" aria-label="个股日内分时">' + svg + '</svg>';
    }

    function stockChartHtml(data) {
      var legend = '<div class="stock-chart-legend">'
        + '<span><i style="background:#c0272d"></i>价格</span>'
        + '<span><i style="background:#e8a13a"></i>均价</span>'
        + '<span><i style="background:#c7cfdc"></i>昨收</span>'
        + '<span><i style="background:#e07178"></i>分钟成交量</span>'
        + '</div>';
      return legend + '<div class="stock-chart-plot stock-minute-plot">' + stockChartSvg(data)
        + '<div class="stock-chart-tip" hidden></div></div>';
    }

    /* ---------- 日K与东财口径筹码 ---------- */

    function stockDailyBars(daily) {
      if (!daily || !daily.kline || !Array.isArray(daily.kline.dates)) return null;
      var k = daily.kline;
      var total = k.dates.length;
      if (!total) return null;
      var count = Math.min(stockChartState.dailyCount || DAILY_LIMIT, total);
      var start = total - count;
      var bars = [];
      for (var index = start; index < total; index++) {
        bars.push({
          date: String(k.dates[index]),
          open: Number(k.open[index]),
          high: Number(k.high[index]),
          low: Number(k.low[index]),
          close: Number(k.close[index]),
          volume: Number(k.volume[index]) || 0,
          amount: Number(k.amount[index]) || 0,
          change: k.change_pct ? k.change_pct[index] : null,
          turnover: k.turnover ? k.turnover[index] : null
        });
      }
      return bars;
    }

    function stockDailyRange(bars) {
      var min = Infinity;
      var max = -Infinity;
      bars.forEach(function (bar) {
        if (Number.isFinite(bar.low)) min = Math.min(min, bar.low);
        if (Number.isFinite(bar.high)) max = Math.max(max, bar.high);
      });
      if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
      if (max <= min) { max += 0.01; min -= 0.01; }
      var pad = (max - min) * 0.05;
      return { min: min - pad, max: max + pad };
    }

    function stockDailyPlotWidth() { return DAILY_W - DAILY_PAD.l - DAILY_PAD.r; }

    function stockDailyX(index, total) {
      if (total <= 1) return DAILY_PAD.l;
      return DAILY_PAD.l + (index / (total - 1)) * stockDailyPlotWidth();
    }

    function stockDailyY(value, range) {
      var ratio = (range.max - Number(value)) / (range.max - range.min);
      return DAILY_PAD.t + Math.max(0, Math.min(1, ratio)) * (DAILY_PRICE_BOTTOM - DAILY_PAD.t);
    }

    function stockDailySvg(daily) {
      var bars = stockChartState.dailyBars;
      if (!bars || !bars.length) return '<div class="stock-chart-empty">无日K数据</div>';
      var range = stockDailyRange(bars);
      if (!range) return '<div class="stock-chart-empty">无有效日K价格</div>';
      var total = bars.length;
      var svg = '';

      for (var t = 0; t <= 4; t++) {
        var value = range.max - (range.max - range.min) * t / 4;
        var gridY = stockDailyY(value, range);
        svg += '<line class="stock-chart-grid" x1="' + DAILY_PAD.l + '" y1="' + gridY.toFixed(1)
          + '" x2="' + (DAILY_W - DAILY_PAD.r) + '" y2="' + gridY.toFixed(1) + '"/>';
      }

      var tickStep = Math.max(1, Math.ceil(total / 6));
      var tickIndexes = [];
      for (var tick = 0; tick < total; tick += tickStep) tickIndexes.push(tick);
      if (tickIndexes[tickIndexes.length - 1] !== total - 1) tickIndexes.push(total - 1);
      tickIndexes.forEach(function (index) {
        var label = bars[index].date.slice(4, 6) + '-' + bars[index].date.slice(6, 8);
        svg += '<line class="stock-chart-grid" x1="' + stockDailyX(index, total).toFixed(1)
          + '" y1="' + DAILY_PAD.t + '" x2="' + stockDailyX(index, total).toFixed(1)
          + '" y2="' + DAILY_VOL_BOTTOM + '"/>'
          + '<text class="stock-chart-axis" x="' + stockDailyX(index, total).toFixed(1)
          + '" y="' + (DAILY_H - 6) + '" text-anchor="middle">' + label + '</text>';
      });

      svg += '<line x1="' + DAILY_PAD.l + '" y1="' + (DAILY_VOL_TOP - 8)
        + '" x2="' + (DAILY_W - DAILY_PAD.r) + '" y2="' + (DAILY_VOL_TOP - 8)
        + '" stroke="#e8edf4" stroke-width="1"/>';

      var maxVolume = 0;
      bars.forEach(function (bar) { maxVolume = Math.max(maxVolume, bar.volume); });
      var slot = stockDailyPlotWidth() / Math.max(1, total);
      /* 同花顺风格：K线占槽位约八成、间距窄，密度随缩放变化 */
      var candleWidth = Math.max(1.2, Math.min(14, slot * 0.8));

      bars.forEach(function (bar, index) {
        var up = bar.close >= bar.open;
        var color = up ? '#d33a44' : '#1e9e6a';
        var x = stockDailyX(index, total);
        if (maxVolume && bar.volume > 0) {
          var volHeight = (bar.volume / maxVolume) * (DAILY_VOL_BOTTOM - DAILY_VOL_TOP);
          svg += '<rect x="' + (x - candleWidth / 2).toFixed(1) + '" y="' + (DAILY_VOL_BOTTOM - volHeight).toFixed(1)
            + '" width="' + candleWidth.toFixed(1) + '" height="' + volHeight.toFixed(1)
            + '" fill="' + color + '" opacity="0.55"/>';
        }
        var highY = stockDailyY(bar.high, range);
        var lowY = stockDailyY(bar.low, range);
        svg += '<line x1="' + x.toFixed(1) + '" y1="' + highY.toFixed(1)
          + '" x2="' + x.toFixed(1) + '" y2="' + lowY.toFixed(1)
          + '" stroke="' + color + '" stroke-width="1"/>';
        var openY = stockDailyY(bar.open, range);
        var closeY = stockDailyY(bar.close, range);
        var bodyTop = Math.min(openY, closeY);
        var bodyHeight = Math.max(1, Math.abs(openY - closeY));
        svg += '<rect x="' + (x - candleWidth / 2).toFixed(1) + '" y="' + bodyTop.toFixed(1)
          + '" width="' + candleWidth.toFixed(1) + '" height="' + bodyHeight.toFixed(1)
          + '" fill="' + color + '"/>';
      });

      var selectX = '';
      var selected = stockChartState.selectedDate;
      for (var sel = 0; sel < bars.length; sel++) {
        if (bars[sel].date === selected) { selectX = stockDailyX(sel, total).toFixed(1); break; }
      }
      svg += '<line class="stock-chart-select" id="stockDailySelectLine" x1="' + (selectX || 0)
        + '" y1="' + DAILY_PAD.t + '" x2="' + (selectX || 0) + '" y2="' + DAILY_VOL_BOTTOM
        + '"' + (selectX ? '' : ' style="display:none"') + '/>';

      svg += '<line class="stock-chart-cross" x1="0" y1="' + DAILY_PAD.t
        + '" x2="0" y2="' + DAILY_VOL_BOTTOM + '" style="display:none"/>';

      return '<svg class="stock-chart-svg stock-chart-svg--daily" viewBox="0 0 ' + DAILY_W + ' ' + DAILY_H
        + '" role="img" aria-label="个股日K线">' + svg + '</svg>';
    }

    function stockDailyChartHtml(daily) {
      var count = stockChartState.dailyBars ? stockChartState.dailyBars.length : DAILY_LIMIT;
      var legend = '<div class="stock-chart-legend">'
        + '<span><i style="background:#d33a44"></i>收涨</span>'
        + '<span><i style="background:#1e9e6a"></i>收跌</span>'
        + '<span><i style="background:#9fb0c6"></i>成交量</span>'
        + '<span>最近 ' + count + ' 个交易日 · 滚轮缩放 / 拖动平移</span>'
        + '</div>';
      return legend + '<div class="stock-daily-canvas">'
        + '<div class="stock-chart-plot stock-daily-plot">' + stockDailySvg(daily)
        + '<div class="stock-chart-tip" hidden></div></div>'
        + stockDailyAxisHtml() + '</div>';
    }

    function stockDailyAxisHtml() {
      var bars = stockChartState.dailyBars;
      if (!bars || !bars.length) return '';
      var range = stockDailyRange(bars);
      if (!range) return '';
      var html = '';
      for (var t = 0; t <= 4; t++) {
        var value = range.max - (range.max - range.min) * t / 4;
        var gridY = stockDailyY(value, range);
        html += '<span style="top:' + (gridY / DAILY_H * 100).toFixed(3) + '%">'
          + stockPriceText(value) + '</span>';
      }
      return '<div class="stock-daily-axis" aria-hidden="true">' + html + '</div>';
    }

    function positionDailyAxis() {
      var body = document.getElementById('stockModalBody');
      if (!body) return;
      var axis = body.querySelector('.stock-daily-axis');
      var svg = body.querySelector('.stock-daily-plot .stock-chart-svg');
      if (!axis || !svg) return;
      var rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      axis.style.width = (DAILY_PAD.l / DAILY_W * rect.width).toFixed(1) + 'px';
      axis.style.height = rect.height.toFixed(1) + 'px';
    }

    function stockDailyBlockHtml(daily) {
      var subtitle = '';
      if (daily && daily.kline && daily.kline.dates && daily.kline.dates.length) {
        subtitle = daily.kline.dates[0] + ' – ' + daily.kline.dates[daily.kline.dates.length - 1];
      }
      var head = '<div class="stock-block-head"><span class="stock-block-title">日K与筹码'
        + (subtitle ? ' <small>' + escapeHtml(subtitle) + '</small>' : '') + '</span>'
        + '<span class="stock-block-hint">前复权 · 悬停联动筹码 · 双击查看当日分时</span></div>';
      var content;
      if (stockDailyState.error && !daily) {
        content = '<div class="stock-chart-note">日K加载失败：'
          + escapeHtml(stockDailyState.error) + '</div>';
      } else if (!daily) {
        content = '<div class="stock-chart-empty">'
          + (stockDailyState.loading ? '日K加载中…' : '暂无日K数据') + '</div>';
      } else {
        var chipPanel;
        if (daily.chips) {
          chipPanel = '<div class="stock-daily-right">'
            + '<div class="stock-chip-head"><span>筹码分布<small id="stockChipDate">'
            + escapeHtml(stockChartState.selectedDate) + '</small></span>'
            + '<span class="stock-chip-head-tools">'
            + '<span class="stock-block-hint">东财口径 · 150 档</span>'
            + '<button class="chip-move-toggle" id="chipMoveToggle" type="button">'
            + (stockChartState.showChipMove ? '筹码变化 ▲' : '筹码变化 ▼') + '</button>'
            + '</span></div>'
            + '<div id="stockChipArea">' + stockChipPanelHtml(daily) + '</div>'
            + '</div>';
        } else {
          chipPanel = '<div class="stock-daily-right"><div class="stock-chart-note">'
            + escapeHtml(daily.chips_error || '缺少流通股本，无法计算筹码分布') + '</div></div>';
        }
        content = '<div class="stock-daily-wrap">'
          + '<div class="stock-daily-left">' + stockDailyChartHtml(daily) + '</div>'
          + chipPanel
          + '</div>'
          + (stockDailyState.error
            ? '<div class="stock-chart-note">最近一次日K刷新失败：'
              + escapeHtml(stockDailyState.error) + '</div>'
            : '');
      }
      return '<section class="stock-block">' + head + content + '</section>';
    }

    function stockChipSnapshot(daily) {
      var chips = daily && daily.chips;
      if (!chips) return null;
      var history = Array.isArray(chips.history) ? chips.history : [];
      if (!history.length) return chips.latest || null;
      var date = stockChartState.selectedDate;
      for (var index = history.length - 1; index >= 0; index--) {
        if (history[index].date === date) return history[index];
      }
      return history[history.length - 1];
    }

    function stockChipStatsHtml(snap) {
      var cost70 = snap.cost_70 || {};
      var cost90 = snap.cost_90 || {};
      function profitText(value) {
        if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
        return (Number(value) * 100).toFixed(1) + '%';
      }
      var concentration = cost70.concentration;
      return '<div class="stock-chip-stats">'
        + '<span>收盘 <b>' + stockPriceText(snap.close) + '</b></span>'
        + '<span>平均成本 <b>' + stockPriceText(snap.avg_cost) + '</b></span>'
        + '<span>获利盘 <b>' + profitText(snap.profit_share) + '</b></span>'
        + '<span>70% <b>' + stockPriceText(cost70.low) + '–' + stockPriceText(cost70.high) + '</b></span>'
        + '<span>90% <b>' + stockPriceText(cost90.low) + '–' + stockPriceText(cost90.high) + '</b></span>'
        + '<span>集中度 <b>' + (concentration === null || concentration === undefined
          ? '—' : (Number(concentration) * 100).toFixed(2) + '%') + '</b></span>'
        + '</div>';
    }

    function stockChipSvg(snap) {
      var shares = Array.isArray(snap.shares) ? snap.shares : [];
      var grid = snap.grid || {};
      var low = Number(grid.low);
      var step = Number(grid.step);
      var count = Number(grid.count) || shares.length;
      if (!shares.length || !Number.isFinite(low) || !Number.isFinite(step) || step <= 0) {
        return '<div class="stock-chart-empty">无筹码分布</div>';
      }
      var geom = stockChartState.chipGeom;
      var aligned = !!(geom && geom.aligned);
      var width = aligned ? geom.width : CHIP_SVG_W;
      var height = aligned ? geom.height : CHIP_SVG_H;
      var pad = aligned
        ? { l: geom.padL, r: geom.padR, t: geom.padT, b: 0 }
        : { l: 44, r: 72, t: 10, b: 16 };
      var plotWidth = width - pad.l - pad.r;
      var plotTop = pad.t;
      var plotBottom = aligned ? geom.plotBottom : height - pad.b;
      var min = aligned ? geom.min : low;
      var max = aligned ? geom.max : low + step * (count - 1);
      if (!(max > min)) max = min + step;
      function yOf(price) {
        return plotTop + (max - price) / (max - min) * (plotBottom - plotTop);
      }
      var maxShare = 0;
      shares.forEach(function (value) { maxShare = Math.max(maxShare, Number(value) || 0); });
      var band = step / (max - min) * (plotBottom - plotTop);
      var svg = '';

      for (var line = 0; line <= 4; line++) {
        var price = max - (max - min) * line / 4;
        var y = yOf(price);
        svg += '<line class="stock-chart-grid" x1="' + pad.l + '" y1="' + y.toFixed(1)
          + '" x2="' + (pad.l + plotWidth) + '" y2="' + y.toFixed(1) + '"/>'
          + '<text class="stock-chart-axis" x="' + (pad.l - 5) + '" y="' + (y + 3.5).toFixed(1)
          + '" text-anchor="end" font-size="10">' + stockPriceText(price) + '</text>';
      }

      var close = Number(snap.close);
      shares.forEach(function (value, index) {
        var price = low + index * step;
        if (price < min - step / 2 || price > max + step / 2) return;
        var widthPx = maxShare ? (Number(value) || 0) / maxShare * plotWidth : 0;
        var inProfit = Number.isFinite(close) && price < close;
        svg += '<rect x="' + pad.l + '" y="' + (yOf(price) - band * 0.42).toFixed(2)
          + '" width="' + Math.max(0.6, widthPx).toFixed(1) + '" height="' + Math.max(0.6, band * 0.84).toFixed(2)
          + '" fill="' + (inProfit ? '#d33a44' : '#9fb0c6') + '" opacity="0.65"/>';
      });

      function rangeLine(price, color, dash) {
        if (price === null || price === undefined || !Number.isFinite(Number(price))) return '';
        var y = yOf(Number(price)).toFixed(1);
        return '<line x1="' + pad.l + '" y1="' + y + '" x2="' + (pad.l + plotWidth) + '" y2="' + y
          + '" stroke="' + color + '" stroke-width="1" stroke-dasharray="' + dash + '"/>';
      }
      var cost70 = snap.cost_70 || {};
      var cost90 = snap.cost_90 || {};
      svg += rangeLine(cost90.low, '#dfe4ee', '2 3') + rangeLine(cost90.high, '#dfe4ee', '2 3');
      svg += rangeLine(cost70.low, '#a9bad2', '3 3') + rangeLine(cost70.high, '#a9bad2', '3 3');

      var avgY = Number.isFinite(Number(snap.avg_cost)) ? yOf(Number(snap.avg_cost)) : null;
      var closeY = Number.isFinite(close) ? yOf(close) : null;
      var avgLabelY = avgY === null ? null : avgY + 3.5;
      var closeLabelY = closeY === null ? null : closeY + 3.5;
      if (avgY !== null && closeY !== null && Math.abs(avgY - closeY) < 12) {
        if (avgY < closeY) { avgLabelY = avgY - 5; closeLabelY = closeY + 10; }
        else { avgLabelY = avgY + 10; closeLabelY = closeY - 5; }
      }
      function clampLabel(value) {
        return Math.max(plotTop + 9, Math.min(height - pad.b, value));
      }
      var labelX = pad.l + plotWidth + 5;
      if (avgY !== null) {
        svg += '<line x1="' + pad.l + '" y1="' + avgY.toFixed(1) + '" x2="' + (pad.l + plotWidth)
          + '" y2="' + avgY.toFixed(1) + '" stroke="#e8a13a" stroke-width="1.2" stroke-dasharray="4 3"/>'
          + '<text x="' + labelX + '" y="' + clampLabel(avgLabelY).toFixed(1)
          + '" fill="#e8a13a" font-size="10">成本 ' + stockPriceText(snap.avg_cost) + '</text>';
      }
      if (closeY !== null) {
        svg += '<line x1="' + pad.l + '" y1="' + closeY.toFixed(1) + '" x2="' + (pad.l + plotWidth)
          + '" y2="' + closeY.toFixed(1) + '" stroke="#152033" stroke-width="1"/>'
          + '<text x="' + labelX + '" y="' + clampLabel(closeLabelY).toFixed(1)
          + '" fill="#152033" font-size="10">收 ' + stockPriceText(close) + '</text>';
      }

      return '<svg class="stock-chip-svg" viewBox="0 0 ' + width + ' ' + height
        + '" role="img" aria-label="筹码分布">' + svg + '</svg>';
    }

    function chipDeltaHtml(delta, digits, suffix, scale) {
      if (delta === null || delta === undefined) return '';
      var value = Number(delta) * (scale || 1);
      if (!Number.isFinite(value)) return '';
      var cls = value > 0 ? 'chip-delta--up' : (value < 0 ? 'chip-delta--down' : 'chip-delta--flat');
      return '<span class="chip-delta ' + cls + '">'
        + (value > 0 ? '+' : '') + value.toFixed(digits) + (suffix || '') + '</span>';
    }

    function stockChipMoveRows(daily) {
      var chips = daily && daily.chips;
      var history = chips && Array.isArray(chips.history) ? chips.history : [];
      if (!history.length) return [];
      var barMap = {};
      (stockChartState.dailyBars || []).forEach(function (bar) { barMap[bar.date] = bar; });
      var rows = [];
      var start = Math.max(0, history.length - 12);
      for (var index = start; index < history.length; index++) {
        var snap = history[index];
        var prev = index > 0 ? history[index - 1] : null;
        var bar = barMap[snap.date] || {};
        var prevConcentration = prev && prev.cost_70 ? prev.cost_70.concentration : null;
        var concentration = snap.cost_70 ? snap.cost_70.concentration : null;
        rows.push({
          date: snap.date,
          close: snap.close,
          change: bar.change,
          turnover: bar.turnover,
          avg: snap.avg_cost,
          avgDelta: prev ? Number(snap.avg_cost) - Number(prev.avg_cost) : null,
          profit: snap.profit_share,
          profitDelta: prev ? Number(snap.profit_share) - Number(prev.profit_share) : null,
          concentration: concentration,
          concentrationDelta: prevConcentration === null || concentration === null
            ? null : Number(concentration) - Number(prevConcentration)
        });
      }
      return rows;
    }

    function stockChipMoveTableHtml(daily) {
      var rows = stockChipMoveRows(daily);
      if (!rows.length) return '<div class="stock-chart-empty">暂无筹码历史</div>';
      var body = '';
      rows.forEach(function (row) {
        var active = row.date === stockChartState.selectedDate ? ' is-active' : '';
        var changeText = row.change === null || row.change === undefined
          ? '—' : Number(row.change).toFixed(2);
        var profitText = row.profit === null || row.profit === undefined
          ? '—' : (Number(row.profit) * 100).toFixed(1) + '%';
        var concentrationText = row.concentration === null || row.concentration === undefined
          ? '—' : (Number(row.concentration) * 100).toFixed(2) + '%';
        var turnoverText = row.turnover === null || row.turnover === undefined
          ? '—' : Number(row.turnover).toFixed(2) + '%';
        body += '<tr class="chip-move-row' + active + '" data-chip-date="' + row.date + '">'
          + '<td>' + row.date.slice(4, 6) + '-' + row.date.slice(6, 8) + '</td>'
          + '<td><span class="chip-move-main">' + stockPriceText(row.close) + '</span>'
          + chipDeltaHtml(row.change, 2, '%') + '</td>'
          + '<td>' + stockPriceText(row.avg) + chipDeltaHtml(row.avgDelta, 2, '') + '</td>'
          + '<td>' + profitText + chipDeltaHtml(row.profitDelta, 1, 'pp', 100) + '</td>'
          + '<td>' + concentrationText + chipDeltaHtml(row.concentrationDelta, 2, 'pp', 100) + '</td>'
          + '<td>' + turnoverText + '</td>'
          + '</tr>';
      });
      return '<table class="chip-move-table">'
        + '<thead><tr><th>日期</th><th>收盘</th><th>成本</th><th>获利盘</th><th>集中度</th><th>换手</th></tr></thead>'
        + '<tbody>' + body + '</tbody></table>'
        + '<div class="stock-chip-note">近 ' + rows.length + ' 日筹码变化；成本上移/获利盘变化反映筹码交换。'
        + '点击行或日K可查看该日分布。</div>';
    }

    function stockChipPanelHtml(daily) {
      var snap = stockChipSnapshot(daily);
      if (!snap) return '<div class="stock-chart-empty">无筹码分布</div>';
      return '<div id="stockChipChart">' + stockChipSvg(snap) + '</div>'
        + '<div id="stockChipStats">' + stockChipStatsHtml(snap) + '</div>'
        + '<div class="stock-chip-note">红色为低于当日收盘价的获利筹码，灰色为套牢筹码；橙色虚线为平均成本，细虚线为 70% / 90% 成本区间。</div>';
    }

    /* 让筹码图的价格轴与日K价格区完全对齐：同一价格范围、同一像素上下边界 */
    function stockChipGeometry() {
      var body = document.getElementById('stockModalBody');
      if (!body) return null;
      var dailySvg = body.querySelector('.stock-daily-plot .stock-chart-svg');
      var chipSvg = body.querySelector('.stock-chip-svg');
      var bars = stockChartState.dailyBars;
      if (!dailySvg || !chipSvg || !bars || !bars.length) return null;
      var range = stockDailyRange(bars);
      if (!range) return null;
      var dailyRect = dailySvg.getBoundingClientRect();
      var chipRect = chipSvg.getBoundingClientRect();
      if (!dailyRect.height || !chipRect.width) return null;
      var priceTop = dailyRect.top + (DAILY_PAD.t / DAILY_H) * dailyRect.height;
      var priceBottom = dailyRect.top + (DAILY_PRICE_BOTTOM / DAILY_H) * dailyRect.height;
      var padTop = priceTop - chipRect.top;
      var plotBottom = priceBottom - chipRect.top;
      if (padTop < 0 || plotBottom - padTop < 80) return null;
      return {
        aligned: true,
        width: Math.max(220, Math.round(chipRect.width)),
        height: Math.max(120, Math.round(plotBottom) + 6),
        padT: Math.round(padTop),
        plotBottom: Math.round(plotBottom),
        padL: 42,
        padR: 70,
        min: range.min,
        max: range.max
      };
    }

    function alignChipAxis() {
      positionDailyAxis();
      var area = document.getElementById('stockChipChart');
      var daily = stockDailyState.data;
      if (!area || !daily || !daily.chips) return;
      var geom = stockChipGeometry();
      var key = geom
        ? 'a:' + geom.width + ':' + geom.height + ':' + geom.padT + ':' + geom.plotBottom
          + ':' + geom.min.toFixed(4) + ':' + geom.max.toFixed(4)
        : 'fallback';
      if (key === stockChartState.chipGeomKey) return;
      stockChartState.chipGeomKey = key;
      stockChartState.chipGeom = geom;
      var snap = stockChipSnapshot(daily);
      if (snap) area.innerHTML = stockChipSvg(snap);
    }

    window.addEventListener('resize', function () {
      if (!document.getElementById('stockChipChart')) return;
      requestAnimationFrame(alignChipAxis);
    });

    function stockChipMoveBlockHtml(daily) {
      if (!daily || !daily.chips) return '';
      var head = '<div class="stock-block-head"><span class="stock-block-title">筹码变化'
        + ' <small>近 12 个交易日</small></span>'
        + '<span class="stock-block-hint">成本上移 / 获利盘变化反映筹码交换，点击行锁定该日</span></div>';
      return '<section class="stock-block" id="stockChipMoveSection"'
        + (stockChartState.showChipMove ? '' : ' hidden') + '>'
        + '<div class="stock-chip-move" id="stockChipMoveArea">'
        + stockChipMoveTableHtml(daily) + '</div></section>';
    }

    function stockMetaHtml(data, daily) {
      var change = data.change_pct;
      var changeText = '—';
      if (change !== null && change !== undefined && Number.isFinite(Number(change))) {
        var num = Number(change);
        changeText = (num > 0 ? '+' : '') + (Math.round(num * 100) / 100) + '%';
      }
      var chips = (daily && daily.chips && daily.chips.latest) || data.chips;
      var profit = chips && chips.profit_share !== null && chips.profit_share !== undefined
        ? (Number(chips.profit_share) * 100).toFixed(1) + '%' : '—';
      var turnover = data.turnover_rate;
      if ((turnover === null || turnover === undefined) && daily) turnover = daily.turnover_rate;
      var turnoverText = turnover === null || turnover === undefined || !Number.isFinite(Number(turnover))
        ? '—' : Number(turnover).toFixed(2) + '%';
      var floatCap = daily ? daily.float_market_cap : null;
      var floatCapText = floatCap === null || floatCap === undefined || !Number.isFinite(Number(floatCap))
        ? '—' : formatAmount(floatCap);
      var totalAmount = 0;
      (data.amount || []).forEach(function (value) { totalAmount += Number(value) || 0; });
      return '<span class="stock-meta-item"><span class="stock-meta-strong">'
        + escapeHtml(data.name || data.symbol) + '</span>'
        + '<span class="stock-meta-label">' + escapeHtml(data.symbol) + '</span></span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">日期</span>'
        + escapeHtml(data.date) + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">最新</span>'
        + '<span class="stock-meta-strong ' + stockChangeClass(change) + '">'
        + stockPriceText(data.last_price) + '</span>'
        + '<span class="' + stockChangeClass(change) + '">' + changeText + '</span></span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">昨收</span>'
        + stockPriceText(data.prev_close) + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">换手</span>'
        + turnoverText + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">流通市值</span>'
        + floatCapText + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">成交额</span>'
        + formatAmount(totalAmount) + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">获利盘</span>'
        + profit + '</span>'
        + '<span class="stock-meta-item"><span class="stock-meta-label">状态</span>'
        + escapeHtml(SESSION_TEXT[data.session] || data.session || '—') + '</span>';
    }

    function stockF10BlockHtml() {
      return '<section class="stock-block" id="stockF10Section">'
        + '<div class="stock-block-head"><span class="stock-block-title">公司资料 F10'
        + ' <small>基本资料 · 主营业务 · 概念题材</small></span>'
        + '<span class="stock-block-hint">同花顺 F10 / 东财 · 按代码缓存 10 分钟</span></div>'
        + '<div class="stock-f10" id="stockF10Body"></div></section>';
    }

    function f10ItemHtml(label, value, href) {
      var text = value === null || value === undefined || value === '' ? '—' : String(value);
      var valueHtml = href
        ? '<a href="' + escapeHtml(href) + '" target="_blank" rel="noopener noreferrer">'
          + escapeHtml(text) + '</a>'
        : escapeHtml(text);
      return '<span class="stock-f10-item"><span class="stock-f10-label">'
        + escapeHtml(label) + '</span><span class="stock-f10-value" title="'
        + escapeHtml(text) + '">' + valueHtml + '</span></span>';
    }

    function f10AmountText(value) {
      var num = Number(value);
      if (value === null || value === undefined || value === '' || !Number.isFinite(num)) return '—';
      if (Math.abs(num) >= 1e8) return (num / 1e8).toFixed(2) + ' 亿';
      if (Math.abs(num) >= 1e4) return (num / 1e4).toFixed(2) + ' 万';
      return String(Math.round(num));
    }

    function f10PriceText(value) {
      var num = Number(value);
      if (value === null || value === undefined || value === '' || !Number.isFinite(num)) return '—';
      return num.toFixed(2);
    }

    function stockF10ConceptHtml(concept) {
      var leaders = (concept.leaders || []).join(' / ');
      return '<div class="stock-f10-concept">'
        + '<div class="stock-f10-concept-head">'
        + '<span class="stock-f10-concept-name">' + escapeHtml(concept.name || '') + '</span>'
        + (leaders ? '<span class="stock-f10-concept-leaders">龙头 ' + escapeHtml(leaders) + '</span>' : '')
        + '</div>'
        + (concept.detail ? '<p class="stock-f10-text">' + escapeHtml(concept.detail) + '</p>' : '')
        + '</div>';
    }

    function stockF10BodyHtml(data) {
      var profile = data.profile || {};
      var business = data.business || {};
      var concepts = Array.isArray(data.concepts) ? data.concepts : [];
      var site = /^https?:\/\//i.test(profile.website || '') ? profile.website : '';
      var items = [
        f10ItemHtml('公司全称', profile.full_name),
        f10ItemHtml('所属行业', profile.sw_industry || profile.industry),
        f10ItemHtml('所属地域', profile.region),
        f10ItemHtml('上市日期', profile.list_date),
        f10ItemHtml('最新价', f10PriceText(profile.latest_price)),
        f10ItemHtml('总市值', f10AmountText(profile.total_market_cap)),
        f10ItemHtml('流通市值', f10AmountText(profile.float_market_cap)),
        f10ItemHtml('总股本', f10AmountText(profile.total_shares)),
        f10ItemHtml('流通股', f10AmountText(profile.float_shares)),
        f10ItemHtml('曾用名', profile.former_names)
      ];
      if (profile.english_name) items.push(f10ItemHtml('英文名称', profile.english_name));
      if (site) items.push(f10ItemHtml('公司网址', profile.website, site));

      var businessHtml = '';
      if (business.main) {
        businessHtml += '<p class="stock-f10-text">' + escapeHtml(business.main) + '</p>';
      }
      var sub = [];
      if (business.product_type) {
        sub.push('<span>产品类型 <b>' + escapeHtml(business.product_type) + '</b></span>');
      }
      if (business.product_names) {
        sub.push('<span>产品名称 <b>' + escapeHtml(business.product_names) + '</b></span>');
      }
      if (sub.length) businessHtml += '<div class="stock-f10-sub">' + sub.join('') + '</div>';
      if (business.scope) {
        businessHtml += '<details class="stock-f10-scope"><summary>经营范围</summary>'
          + '<p>' + escapeHtml(business.scope) + '</p></details>';
      }
      if (!businessHtml) businessHtml = '<p class="stock-f10-text">—</p>';

      var conceptsHtml = concepts.length
        ? concepts.slice(0, 8).map(stockF10ConceptHtml).join('')
        : '<p class="stock-f10-text">暂无概念题材数据</p>';
      if (concepts.length > 8) {
        conceptsHtml += '<details class="stock-f10-more"><summary>展开全部 '
          + concepts.length + ' 个概念</summary>'
          + concepts.slice(8).map(stockF10ConceptHtml).join('') + '</details>';
      }

      var failed = (data.errors || []).map(function (item) {
        var names = {
          profile: '基本资料', company: '公司概况',
          business: '主营业务', concepts: '概念题材'
        };
        return names[item.section] || item.section;
      });
      var note = '<div class="stock-f10-note">数据来源：同花顺 F10 · 东方财富'
        + (data.fetched_at ? ' · ' + escapeHtml(data.fetched_at.replace('T', ' ').slice(5, 19)) : '')
        + (failed.length ? ' · 部分获取失败：' + escapeHtml(failed.join('、')) : '')
        + '</div>';

      return '<div class="stock-f10-grid">' + items.join('') + '</div>'
        + '<section><div class="stock-block-head"><span class="stock-block-title">主营业务</span>'
        + '<span class="stock-block-hint">同花顺个股经营分析</span></div>' + businessHtml + '</section>'
        + '<section><div class="stock-block-head"><span class="stock-block-title">概念题材'
        + ' <small>' + concepts.length + ' 个</small></span>'
        + '<span class="stock-block-hint">同花顺 F10 概念，点开可看说明</span></div>'
        + '<div class="stock-f10-concepts">' + conceptsHtml + '</div></section>'
        + note;
    }

    function renderStockF10() {
      var body = el('stockF10Body');
      if (!body) return;
      var code = stockChartState.code;
      if (!code) {
        body.innerHTML = '';
        return;
      }
      if (stockF10State.code !== code || (!stockF10State.data && !stockF10State.error)) {
        body.innerHTML = '<div class="stock-f10-loading">公司资料加载中…</div>';
        return;
      }
      if (!stockF10State.data) {
        body.innerHTML = '<div class="stock-f10-loading">公司资料加载失败：'
          + escapeHtml(stockF10State.error || '无可用数据') + '</div>';
        return;
      }
      body.innerHTML = stockF10BodyHtml(stockF10State.data);
    }

    function loadStockF10(code) {
      if (!code) return;
      var cached = stockF10Cache[code];
      if (cached && Date.now() - cached.at < F10_CACHE_TTL) {
        stockF10State.code = code;
        stockF10State.data = cached.data;
        stockF10State.loading = false;
        stockF10State.error = '';
        renderStockF10();
        return;
      }
      var requestId = ++stockF10State.requestId;
      stockF10State.code = code;
      stockF10State.data = null;
      stockF10State.loading = true;
      stockF10State.error = '';
      renderStockF10();
      requestJson(
        '/api/stock-f10?symbol=' + encodeURIComponent(code),
        null,
        20000,
        '公司资料请求超时（20 秒），请检查网络'
      ).then(function (data) {
        if (requestId !== stockF10State.requestId || code !== stockChartState.code) return;
        if (!data) throw new Error('接口返回格式异常：空响应');
        stockF10State.loading = false;
        stockF10State.data = data;
        stockF10State.error = '';
        stockF10Cache[code] = { at: Date.now(), data: data };
        renderStockF10();
      }).catch(function (error) {
        if (requestId !== stockF10State.requestId || code !== stockChartState.code) return;
        stockF10State.loading = false;
        stockF10State.error = error instanceof Error ? error.message : String(error);
        renderStockF10();
      });
    }

    var STOCK_TABS = [
      { key: 'minute', label: '分时' },
      { key: 'daily', label: '日K与筹码' },
      { key: 'f10', label: '公司资料 F10' }
    ];

    function stockTabBarHtml() {
      return '<div class="stock-tabs" role="tablist">'
        + STOCK_TABS.map(function (tab) {
          var active = stockChartState.tab === tab.key;
          return '<button class="stock-tab' + (active ? ' is-active' : '') + '"'
            + ' type="button" role="tab" data-stock-tab="' + tab.key + '"'
            + ' aria-selected="' + (active ? 'true' : 'false') + '">'
            + tab.label + '</button>';
        }).join('')
        + '</div>';
    }

    function stockTabPanelHtml(key, inner) {
      var active = stockChartState.tab === key;
      return '<div class="stock-tab-panel' + (active ? ' is-active' : '') + '"'
        + ' data-stock-panel="' + key + '" role="tabpanel"'
        + (active ? '' : ' hidden') + '>' + inner + '</div>';
    }

    function stockTabbedBodyHtml(minuteHtml, dailyHtml) {
      return stockTabBarHtml()
        + stockTabPanelHtml('minute', minuteHtml)
        + stockTabPanelHtml('daily', dailyHtml)
        + stockTabPanelHtml('f10', stockF10BlockHtml());
    }

    /* 隐藏面板宽度为 0，切到日K时再恢复滚动位置并对齐筹码轴 */
    function applyStockTab() {
      var body = el('stockModalBody');
      if (!body) return;
      Array.prototype.forEach.call(body.querySelectorAll('.stock-tab'), function (button) {
        var active = button.getAttribute('data-stock-tab') === stockChartState.tab;
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      Array.prototype.forEach.call(body.querySelectorAll('.stock-tab-panel'), function (panel) {
        var active = panel.getAttribute('data-stock-panel') === stockChartState.tab;
        panel.hidden = !active;
        panel.classList.toggle('is-active', active);
      });
      if (stockChartState.tab !== 'daily') return;
      var plot = body.querySelector('.stock-daily-plot');
      if (plot) {
        var maxScroll = plot.scrollWidth;
        plot.scrollLeft = stockChartState.dailyScroll === null
          ? maxScroll : stockChartState.dailyScroll;
        stockChartState.dailyScroll = plot.scrollLeft;
      }
      alignChipAxis();
      updateStockDailySelectLine();
    }

    function bindStockTabs() {
      var body = el('stockModalBody');
      if (!body) return;
      Array.prototype.forEach.call(body.querySelectorAll('.stock-tab'), function (button) {
        button.addEventListener('click', function () {
          var key = button.getAttribute('data-stock-tab');
          if (!key || key === stockChartState.tab) return;
          if (stockChartState.tab === 'daily') {
            var plot = body.querySelector('.stock-daily-plot');
            if (plot) stockChartState.dailyScroll = plot.scrollLeft;
          }
          stockChartState.tab = key;
          applyStockTab();
        });
      });
    }

    function renderStockChart() {
      var meta = el('stockModalMeta');
      var body = el('stockModalBody');
      var data = stockChartState.data;
      var daily = stockDailyState.data;

      if (stockChartState.code) {
        el('stockModalTitle').textContent = stockChartState.name
          ? stockChartState.name + ' 走势' : '个股走势';
      }

      if (!stockChartState.code) {
        meta.innerHTML = '';
        body.innerHTML = '<div class="stock-chart-empty">输入股票代码后加载，或直接点击连板天梯中的个股。</div>';
        return;
      }

      if (stockChartState.error && !data) {
        meta.innerHTML = '';
        body.innerHTML = stockTabbedBodyHtml(
          '<div class="stock-chart-note">分时加载失败：'
            + escapeHtml(stockChartState.error) + '</div>',
          stockDailyBlockHtml(daily) + stockChipMoveBlockHtml(daily)
        );
        bindStockTabs();
        bindStockDailyPlot();
        bindStockChipRows();
        bindChipMoveToggle();
        renderStockF10();
        applyStockTab();
        return;
      }

      if (!data) {
        meta.innerHTML = '';
        body.innerHTML = '<div class="stock-chart-empty">'
          + (stockChartState.loading ? '分时加载中…' : '暂无数据') + '</div>';
        return;
      }

      meta.innerHTML = stockMetaHtml(data, daily);
      var intro = '<div class="stock-block-head"><span class="stock-block-title">分时 <small>'
        + escapeHtml(data.date || '') + '</small></span>'
        + '<span class="stock-block-hint">TickFlow 实时 · 均价线 · 昨收线</span></div>';
      var previousPlot = body.querySelector('.stock-daily-plot');
      if (previousPlot && previousPlot.scrollWidth) {
        stockChartState.dailyScroll = previousPlot.scrollLeft;
      }
      body.innerHTML = stockTabbedBodyHtml(
        '<section class="stock-block">' + intro + stockChartHtml(data) + '</section>'
          + (stockChartState.error
            ? '<div class="stock-chart-note">最近一次分时刷新失败：'
              + escapeHtml(stockChartState.error) + '</div>'
            : ''),
        stockDailyBlockHtml(daily) + stockChipMoveBlockHtml(daily)
      );
      var plot = body.querySelector('.stock-minute-plot');
      if (plot) {
        plot.addEventListener('mousemove', function (event) { stockChartHover(plot, event); });
        plot.addEventListener('mouseleave', function () {
          var cross = plot.querySelector('.stock-chart-cross');
          if (cross) cross.style.display = 'none';
          var tip = plot.querySelector('.stock-chart-tip');
          if (tip) tip.hidden = true;
        });
      }
      bindStockDailyPlot();
      bindStockChipRows();
      bindChipMoveToggle();
      bindStockTabs();
      renderStockF10();
      applyStockTab();
    }

    function bindChipMoveToggle() {
      var button = document.getElementById('chipMoveToggle');
      var section = document.getElementById('stockChipMoveSection');
      if (!button || !section) return;
      button.addEventListener('click', function () {
        stockChartState.showChipMove = !stockChartState.showChipMove;
        section.hidden = !stockChartState.showChipMove;
        button.textContent = stockChartState.showChipMove ? '筹码变化 ▲' : '筹码变化 ▼';
      });
    }

    /* ---------- 日K / 筹码联动 ---------- */

    function stockDailyIndexAt(plot, event) {
      var svg = plot.querySelector('.stock-chart-svg');
      var bars = stockChartState.dailyBars;
      if (!svg || !bars || !bars.length) return -1;
      var rect = svg.getBoundingClientRect();
      if (!rect.width) return -1;
      var viewX = (event.clientX - rect.left) / rect.width * DAILY_W;
      var right = DAILY_W - DAILY_PAD.r;
      if (viewX < DAILY_PAD.l || viewX > right) return -1;
      var ratio = (viewX - DAILY_PAD.l) / (right - DAILY_PAD.l);
      return Math.max(0, Math.min(bars.length - 1, Math.round(ratio * (bars.length - 1))));
    }

    function stockDailyTipHtml(bar) {
      var changeText = '—';
      var changeCls = '';
      if (bar.change !== null && bar.change !== undefined && Number.isFinite(Number(bar.change))) {
        var num = Number(bar.change);
        changeText = (num > 0 ? '+' : '') + num.toFixed(2) + '%';
        changeCls = stockChangeClass(num);
      }
      var turnover = bar.turnover === null || bar.turnover === undefined
        ? '—' : Number(bar.turnover).toFixed(2) + '%';
      return '<div class="stock-chart-tip-time">' + escapeHtml(bar.date) + '</div>'
        + '<div class="stock-chart-tip-row"><span>开盘</span><b>' + stockPriceText(bar.open) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>最高</span><b>' + stockPriceText(bar.high) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>最低</span><b>' + stockPriceText(bar.low) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>收盘</span><b>' + stockPriceText(bar.close) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>涨跌</span><b class="' + changeCls + '">'
        + changeText + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>换手</span><b>' + turnover + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>成交额</span><b>' + formatAmount(bar.amount) + '</b></div>';
    }

    function stockDailyHover(plot, event) {
      if (stockChartState.dailyDragging) return;
      var bars = stockChartState.dailyBars;
      var index = stockDailyIndexAt(plot, event);
      if (index < 0 || !bars) return;
      var bar = bars[index];
      var cross = plot.querySelector('.stock-chart-cross');
      if (cross) {
        var x = stockDailyX(index, bars.length).toFixed(1);
        cross.setAttribute('x1', x);
        cross.setAttribute('x2', x);
        cross.style.display = 'block';
      }
      var tip = plot.querySelector('.stock-chart-tip');
      if (!tip) return;
      tip.innerHTML = stockDailyTipHtml(bar);
      tip.hidden = false;
      var plotRect = plot.getBoundingClientRect();
      var left = event.clientX - plotRect.left + 14;
      if (left + 184 > plotRect.width) left = event.clientX - plotRect.left - 186;
      tip.style.left = Math.max(4, left) + 'px';
      tip.style.top = '8px';
      setStockSelectedDay(bar.date);
    }

    function bindStockDailyPlot() {
      var plot = el('stockModalBody').querySelector('.stock-daily-plot');
      if (!plot || !stockDailyState.data) return;
      plot.addEventListener('mousemove', function (event) { stockDailyHover(plot, event); });
      plot.addEventListener('mouseleave', function () {
        if (stockChartState.dailyDragging) return;
        var cross = plot.querySelector('.stock-chart-cross');
        if (cross) cross.style.display = 'none';
        var tip = plot.querySelector('.stock-chart-tip');
        if (tip) tip.hidden = true;
        var bars = stockChartState.dailyBars || [];
        var fallback = stockChartState.pinnedDate
          || (bars.length ? bars[bars.length - 1].date : '');
        setStockSelectedDay(fallback);
      });
      plot.addEventListener('click', function (event) {
        if (stockChartState.suppressDailyClick) {
          stockChartState.suppressDailyClick = false;
          return;
        }
        var bars = stockChartState.dailyBars || [];
        var index = stockDailyIndexAt(plot, event);
        if (index < 0 || index >= bars.length) return;
        stockChartState.pinnedDate = bars[index].date;
        setStockSelectedDay(bars[index].date, true);
      });
      plot.addEventListener('dblclick', function (event) {
        var bars = stockChartState.dailyBars || [];
        var index = stockDailyIndexAt(plot, event);
        if (index < 0 || index >= bars.length) return;
        event.preventDefault();
        openStockDayChart(bars[index].date);
      });
      plot.addEventListener('scroll', function () {
        stockChartState.dailyScroll = plot.scrollLeft;
      });
      bindStockDailyWheel(plot);
      bindStockDailyPan(plot);
    }

    function bindStockDailyWheel(plot) {
      plot.addEventListener('wheel', function (event) { stockDailyZoom(plot, event); }, { passive: false });
    }

    function bindStockDailyPan(plot) {
      plot.addEventListener('mousedown', function (event) {
        if (event.button !== 0 || !stockChartState.dailyBars) return;
        var startX = event.clientX;
        var startScroll = plot.scrollLeft;
        var moved = false;
        stockChartState.dailyDragging = true;
        stockChartState.suppressDailyClick = false;
        plot.classList.add('is-dragging');
        function onMove(moveEvent) {
          var delta = moveEvent.clientX - startX;
          if (!moved && Math.abs(delta) > 3) moved = true;
          if (!moved) return;
          plot.scrollLeft = startScroll - delta;
          var cross = plot.querySelector('.stock-chart-cross');
          if (cross) cross.style.display = 'none';
          var tip = plot.querySelector('.stock-chart-tip');
          if (tip) tip.hidden = true;
        }
        function onUp() {
          window.removeEventListener('mousemove', onMove);
          window.removeEventListener('mouseup', onUp);
          stockChartState.dailyDragging = false;
          plot.classList.remove('is-dragging');
          if (moved) stockChartState.suppressDailyClick = true;
        }
        window.addEventListener('mousemove', onMove);
        window.addEventListener('mouseup', onUp);
      });
    }

    /* 同花顺式缩略：滚轮增减可见K线根数（40–120），以指针下的日期为锚点 */
    function stockDailyZoom(plot, event) {
      if (!stockDailyState.data || !stockChartState.dailyBars) return;
      var kline = stockDailyState.data.kline;
      var total = kline && Array.isArray(kline.dates) ? kline.dates.length : 0;
      var maxCount = Math.min(DAILY_LIMIT, total);
      if (!maxCount) return;
      var next = stockChartState.dailyCount;
      if (event.deltaY < 0) next = Math.max(DAILY_MIN, Math.round(next * 0.85));
      else next = Math.min(maxCount, Math.round(next * 1.18));
      if (next === stockChartState.dailyCount) return;
      event.preventDefault();

      var plotRect = plot.getBoundingClientRect();
      var cursorX = event.clientX - plotRect.left;
      var anchorDate = '';
      var index = stockDailyIndexAt(plot, event);
      if (index >= 0) anchorDate = stockChartState.dailyBars[index].date;

      stockChartState.dailyCount = next;
      stockChartState.dailyBars = stockDailyBars(stockDailyState.data);
      renderStockDailyBlock();

      var newPlot = el('stockModalBody').querySelector('.stock-daily-plot');
      if (!newPlot) return;
      var newSvg = newPlot.querySelector('.stock-chart-svg');
      var newRect = newSvg ? newSvg.getBoundingClientRect() : null;
      var keep = -1;
      var bars = stockChartState.dailyBars;
      for (var i = 0; i < bars.length; i++) {
        if (bars[i].date === anchorDate) { keep = i; break; }
      }
      if (newRect && newRect.width && keep >= 0) {
        var xPx = stockDailyX(keep, bars.length) / DAILY_W * newRect.width;
        newPlot.scrollLeft = Math.max(0, Math.min(
          newPlot.scrollWidth - newPlot.clientWidth,
          xPx - cursorX));
      } else {
        newPlot.scrollLeft = newPlot.scrollWidth;
      }
      stockChartState.dailyScroll = newPlot.scrollLeft;
    }

    /* 仅重绘日K区块，避免缩放时重建分时图 */
    function renderStockDailyBlock() {
      var body = el('stockModalBody');
      var wrap = body ? body.querySelector('.stock-daily-wrap') : null;
      if (!body || !wrap || !wrap.parentNode) return;
      wrap.parentNode.outerHTML = stockDailyBlockHtml(stockDailyState.data);
      bindStockDailyPlot();
      bindChipMoveToggle();
      requestAnimationFrame(function () {
        alignChipAxis();
        updateStockDailySelectLine();
      });
    }

    function bindStockChipRows() {
      var area = document.getElementById('stockChipMoveArea');
      if (!area) return;
      var rows = area.querySelectorAll('.chip-move-row');
      Array.prototype.forEach.call(rows, function (row) {
        row.addEventListener('click', function () {
          var date = row.getAttribute('data-chip-date');
          if (!date) return;
          stockChartState.pinnedDate = date;
          setStockSelectedDay(date, true);
        });
      });
    }

    function updateStockDailySelectLine() {
      var line = document.getElementById('stockDailySelectLine');
      var bars = stockChartState.dailyBars || [];
      if (!line) return;
      var index = -1;
      for (var i = 0; i < bars.length; i++) {
        if (bars[i].date === stockChartState.selectedDate) { index = i; break; }
      }
      if (index < 0) { line.style.display = 'none'; return; }
      var x = stockDailyX(index, bars.length).toFixed(1);
      line.setAttribute('x1', x);
      line.setAttribute('x2', x);
      line.style.display = 'block';
    }

    function setStockSelectedDay(date, force) {
      if (!date) return;
      if (!force && date === stockChartState.selectedDate) return;
      stockChartState.selectedDate = date;
      var label = document.getElementById('stockChipDate');
      if (label) label.textContent = date;
      var daily = stockDailyState.data;
      if (daily && daily.chips) {
        var snap = stockChipSnapshot(daily);
        var chart = document.getElementById('stockChipChart');
        var stats = document.getElementById('stockChipStats');
        if (snap && chart) chart.innerHTML = stockChipSvg(snap);
        if (snap && stats) stats.innerHTML = stockChipStatsHtml(snap);
      }
      var moveArea = document.getElementById('stockChipMoveArea');
      if (moveArea && daily && daily.chips) {
        moveArea.innerHTML = stockChipMoveTableHtml(daily);
        bindStockChipRows();
      }
      updateStockDailySelectLine();
    }

    function defaultStockSelectedDate() {
      var bars = stockChartState.dailyBars || [];
      if (!bars.length) { stockChartState.selectedDate = ''; return; }
      var valid = function (date) {
        if (!date) return false;
        for (var i = 0; i < bars.length; i++) if (bars[i].date === date) return true;
        return false;
      };
      if (!valid(stockChartState.pinnedDate)) stockChartState.pinnedDate = '';
      if (valid(stockChartState.selectedDate)) return;
      stockChartState.selectedDate = stockChartState.pinnedDate
        || bars[bars.length - 1].date;
    }

    function stockChartHover(plot, event, source) {
      var data = source || stockChartState.data;
      if (!data || !Array.isArray(data.times) || data.times.length < 2) return;
      var svg = plot.querySelector('.stock-chart-svg');
      if (!svg) return;
      var rect = svg.getBoundingClientRect();
      if (!rect.width) return;

      var viewX = (event.clientX - rect.left) / rect.width * CHART_W;
      var plotRight = CHART_W - CHART_PAD.r;
      if (viewX < CHART_PAD.l || viewX > plotRight) return;

      var total = data.times.length;
      var target = (viewX - CHART_PAD.l) / stockPlotWidth() * SESSION_SPAN;
      var index = 0;
      var bestDist = Infinity;
      for (var i = 0; i < total; i++) {
        var dist = Math.abs(stockSessionPosition(data.times[i]) - target);
        if (dist < bestDist) {
          bestDist = dist;
          index = i;
        }
      }
      var x = stockChartX(index, data.times);

      var cross = plot.querySelector('.stock-chart-cross');
      if (cross) {
        cross.setAttribute('x1', x);
        cross.setAttribute('x2', x);
        cross.style.display = 'block';
      }

      var price = data.price[index];
      var avg = data.avg ? data.avg[index] : null;
      var volume = data.volume ? data.volume[index] : null;
      var amount = data.amount ? data.amount[index] : null;
      var changeText = '—';
      var changeCls = '';
      if (price !== null && price !== undefined && data.prev_close) {
        var pct = (Number(price) / Number(data.prev_close) - 1) * 100;
        changeText = (pct > 0 ? '+' : '') + pct.toFixed(2) + '%';
        changeCls = stockChangeClass(pct);
      }

      var tip = plot.querySelector('.stock-chart-tip');
      if (!tip) return;
      tip.innerHTML = '<div class="stock-chart-tip-time">' + escapeHtml(data.times[index]) + '</div>'
        + '<div class="stock-chart-tip-row"><span>价格</span><b>' + stockPriceText(price) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>涨跌</span><b class="' + changeCls + '">' + changeText + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>均价</span><b>' + stockPriceText(avg) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>成交量</span><b>' + stockVolumeText(volume) + '</b></div>'
        + '<div class="stock-chart-tip-row"><span>成交额</span><b>' + formatAmount(amount) + '</b></div>';
      tip.hidden = false;
      var plotRect = plot.getBoundingClientRect();
      var left = event.clientX - plotRect.left + 14;
      if (left + 184 > plotRect.width) left = event.clientX - plotRect.left - 186;
      tip.style.left = Math.max(4, left) + 'px';
      tip.style.top = '8px';
    }

    function loadStockChart(silent) {
      var raw = (silent ? stockChartState.code : el('stockCodeInput').value).trim();
      var code = raw.toUpperCase();
      if (!code) {
        chartStateClear('请输入股票代码或名称，例如 600000 / 联特科技');
        return;
      }
      if (!/^\d{6}(\.(SH|SZ|BJ))?$/.test(code)) {
        if (silent) return;
        el('stockModalBody').innerHTML = '<div class="stock-chart-empty">正在解析「'
          + escapeHtml(raw) + '」…</div>';
        resolveStockCode(raw).then(function (hit) {
          el('stockCodeInput').value = hit.code;
          loadStockChart();
        }).catch(function (error) {
          chartStateClear('无法识别「' + raw + '」：'
            + (error instanceof Error ? error.message : String(error)));
        });
        return;
      }

      stockChartState.code = code;
      var requestId = ++stockChartState.requestId;
      stockChartState.loading = true;
      if (!silent) stockChartState.data = null;
      stockChartState.error = '';
      loadStockDaily(!silent);
      if (!silent) loadStockF10(code);
      renderStockChart();

      requestJson(
        '/api/intraday-minute?symbol=' + encodeURIComponent(code)
          + '&period=1m&count=250&chips=0',
        null,
        15000,
        '分时请求超时（15 秒），请检查网络'
      ).then(function (data) {
        if (requestId !== stockChartState.requestId) return;
        if (!data || !Array.isArray(data.times) || !Array.isArray(data.price)) {
          throw new Error('接口返回格式异常：缺少 times/price');
        }
        stockChartState.loading = false;
        stockChartState.data = data;
        stockChartState.name = data.name || stockChartState.name;
        el('stockCodeInput').value = data.symbol || code;
        renderStockChart();
      }).catch(function (error) {
        if (requestId !== stockChartState.requestId) return;
        stockChartState.loading = false;
        stockChartState.error = error instanceof Error ? error.message : String(error);
        renderStockChart();
      });
    }

    /* 双击日K：独立小窗只展示该交易日分时，原走势弹窗保持不变 */
    function renderStockDayChart() {
      var body = el('stockDayBody');
      if (!body) return;
      var state = stockDayState;
      if (state.error) {
        body.innerHTML = '<div class="stock-chart-note">分时加载失败：'
          + escapeHtml(state.error) + '</div>';
        return;
      }
      var data = state.data;
      if (!data) {
        body.innerHTML = '<div class="stock-chart-empty">'
          + (state.loading ? '分时加载中…' : '暂无数据') + '</div>';
        return;
      }
      el('stockDayTitle').textContent = (data.name || stockChartState.name || data.code)
        + ' ' + data.date + ' 分时';
      body.innerHTML = stockChartHtml(data);
      var plot = body.querySelector('.stock-minute-plot');
      if (plot) {
        plot.addEventListener('mousemove', function (event) {
          stockChartHover(plot, event, data);
        });
        plot.addEventListener('mouseleave', function () {
          var cross = plot.querySelector('.stock-chart-cross');
          if (cross) cross.style.display = 'none';
          var tip = plot.querySelector('.stock-chart-tip');
          if (tip) tip.hidden = true;
        });
      }
    }

    function openStockDayChart(date) {
      var code = stockChartState.code;
      if (!code || !/^\d{8}$/.test(String(date || ''))) return;
      var requestId = ++stockDayState.requestId;
      stockDayState.code = code;
      stockDayState.data = null;
      stockDayState.error = '';
      stockDayState.loading = true;
      el('stockDayModal').hidden = false;
      document.body.classList.add('chart-open');
      el('stockDayTitle').textContent = (stockChartState.name || code) + ' ' + date + ' 分时';
      renderStockDayChart();
      requestJson(
        '/api/intraday-minute?symbol=' + encodeURIComponent(code)
          + '&period=1m&count=250&chips=0&date=' + encodeURIComponent(date),
        null,
        15000,
        '当日分时请求超时（15 秒），请检查网络'
      ).then(function (data) {
        if (requestId !== stockDayState.requestId || code !== stockChartState.code) return;
        if (!data || !Array.isArray(data.times) || !Array.isArray(data.price)) {
          throw new Error('接口返回格式异常：缺少 times/price');
        }
        stockDayState.loading = false;
        stockDayState.data = data;
        renderStockDayChart();
      }).catch(function (error) {
        if (requestId !== stockDayState.requestId || code !== stockChartState.code) return;
        stockDayState.loading = false;
        stockDayState.error = error instanceof Error ? error.message : String(error);
        renderStockDayChart();
      });
    }

    function closeStockDayChart() {
      var modal = el('stockDayModal');
      if (!modal || modal.hidden) return;
      stockDayState.requestId += 1;
      stockDayState.code = '';
      stockDayState.data = null;
      stockDayState.loading = false;
      stockDayState.error = '';
      el('stockDayBody').innerHTML = '';
      modal.hidden = true;
    }

    /* ---------- 实时行情（3 秒轮询，只更新现价/涨幅，不重绘分时） ---------- */

    function updateStockCurrentMarker(changePct) {
      var data = stockChartState.data;
      var plot = document.querySelector('#stockModalBody .stock-minute-plot');
      if (!data || !plot) return;
      var price = Number(data.last_price);
      var range = stockChartRange(data);
      if (!range || !Number.isFinite(price)) return;
      var pct = Number(changePct);
      var flat = !Number.isFinite(pct) || pct === 0;
      var color = flat ? '#6c778a' : (pct > 0 ? '#c0272d' : '#1e9e6a');
      var y = stockChartY(price, range);
      var line = plot.querySelector('.stock-chart-current-line');
      if (line) {
        line.setAttribute('y1', y.toFixed(1));
        line.setAttribute('y2', y.toFixed(1));
        line.setAttribute('stroke', color);
      }
      var pillY = Math.max(CHART_PAD.t + 10, Math.min(CHART_PRICE_BOTTOM - 10, y));
      var pills = plot.querySelectorAll('.stock-chart-current-pill');
      for (var i = 0; i < pills.length; i++) {
        pills[i].setAttribute('y', (pillY - 9).toFixed(1));
        pills[i].setAttribute('fill', color);
      }
      var priceText = plot.querySelector('.stock-chart-current-price');
      if (priceText) {
        priceText.setAttribute('y', (pillY + 4).toFixed(1));
        priceText.textContent = stockPriceText(price);
      }
      var pctText = plot.querySelector('.stock-chart-current-pct');
      if (pctText) {
        pctText.setAttribute('y', (pillY + 4).toFixed(1));
        pctText.textContent = Number.isFinite(pct)
          ? (pct > 0 ? '+' : '') + pct.toFixed(2) + '%' : '—';
      }
    }

    function applyLiveQuote(quote) {
      var data = stockChartState.data;
      if (!data || (quote.code && data.code && quote.code !== data.code)) return;
      var price = Number(quote.price);
      if (!Number.isFinite(price)) return;
      data.last_price = price;
      if (quote.prev_close !== null && quote.prev_close !== undefined) {
        data.prev_close = quote.prev_close;
      }
      if (quote.change_pct !== null && quote.change_pct !== undefined) {
        data.change_pct = quote.change_pct;
      } else if (Number(data.prev_close) > 0) {
        data.change_pct = (price / Number(data.prev_close) - 1) * 100;
      }
      if (quote.turnover_rate !== null && quote.turnover_rate !== undefined) {
        data.turnover_rate = quote.turnover_rate;
      }
      if (quote.session) data.session = quote.session;
      if (quote.name && !stockChartState.name) stockChartState.name = quote.name;
      var meta = el('stockModalMeta');
      if (meta) meta.innerHTML = stockMetaHtml(data, stockDailyState.data);
      updateStockCurrentMarker(data.change_pct);
    }

    function refreshStockQuote() {
      var code = stockChartState.code;
      var data = stockChartState.data;
      if (!code || !data || stockQuoteState.loading) return;
      if (data.session !== 'regular' && data.session !== 'pre_market') return;
      stockQuoteState.loading = true;
      requestJson(
        '/api/stock-quote?symbols=' + encodeURIComponent(code),
        null,
        8000,
        '行情请求超时（8 秒）'
      ).then(function (payload) {
        if (code !== stockChartState.code) return;
        var quote = payload && payload.quotes && payload.quotes[0];
        if (quote) applyLiveQuote(quote);
      }).catch(function () {
        /* 静默失败：保留上一次价格 */
      }).then(function () {
        stockQuoteState.loading = false;
      });
    }

    function loadStockDaily(force) {
      var code = stockChartState.code;
      if (!code) return;
      var cached = stockDailyCache[code];
      if (!force && cached && Date.now() - cached.at < DAILY_CACHE_TTL) {
        stockDailyState.data = cached.data;
        stockDailyState.loading = false;
        stockDailyState.error = '';
        stockChartState.dailyBars = stockDailyBars(cached.data);
        defaultStockSelectedDate();
        return;
      }
      var requestId = ++stockDailyState.requestId;
      stockDailyState.loading = true;
      stockDailyState.error = '';
      requestJson(
        '/api/stock-daily?symbol=' + encodeURIComponent(code) + '&count=250&chips=1',
        null,
        20000,
        '日K请求超时（20 秒），请检查网络'
      ).then(function (data) {
        if (requestId !== stockDailyState.requestId || code !== stockChartState.code) return;
        if (!data || !data.kline || !Array.isArray(data.kline.dates)) {
          throw new Error('接口返回格式异常：缺少 kline');
        }
        stockDailyState.loading = false;
        stockDailyState.data = data;
        stockDailyState.error = '';
        stockChartState.dailyBars = stockDailyBars(data);
        if (!stockChartState.name && data.name) stockChartState.name = data.name;
        stockDailyCache[code] = { at: Date.now(), data: data };
        defaultStockSelectedDate();
        renderStockChart();
      }).catch(function (error) {
        if (requestId !== stockDailyState.requestId || code !== stockChartState.code) return;
        stockDailyState.loading = false;
        stockDailyState.error = error instanceof Error ? error.message : String(error);
        renderStockChart();
      });
    }

    function chartStateClear(message) {
      stockChartState.requestId += 1;
      stockChartState.code = '';
      stockChartState.name = '';
      stockChartState.data = null;
      stockChartState.loading = false;
      stockChartState.error = '';
      stockChartState.selectedDate = '';
      stockChartState.pinnedDate = '';
      stockChartState.dailyBars = null;
      stockChartState.dailyCount = DAILY_LIMIT;
      stockChartState.dailyDragging = false;
      stockChartState.suppressDailyClick = false;
      stockChartState.dailyScroll = null;
      stockChartState.showChipMove = false;
      stockChartState.chipGeom = null;
      stockChartState.chipGeomKey = '';
      closeStockDayChart();
      stockChartState.tab = 'minute';
      stockDailyState.requestId += 1;
      stockDailyState.data = null;
      stockDailyState.loading = false;
      stockDailyState.error = '';
      stockF10State.requestId += 1;
      stockF10State.code = '';
      stockF10State.data = null;
      stockF10State.loading = false;
      stockF10State.error = '';
      el('stockCodeInput').value = '';
      el('stockModalTitle').textContent = '个股走势';
      renderStockChart();
      if (message) {
        el('stockModalBody').innerHTML = '<div class="stock-chart-empty">' + escapeHtml(message) + '</div>';
      }
      el('stockCodeInput').focus();
    }

    function openStockChart(code, name) {
      el('stockModal').hidden = false;
      document.body.classList.add('chart-open');
      if (code) {
        stockChartState.code = String(code);
        stockChartState.name = name || '';
        stockChartState.data = null;
        stockChartState.error = '';
        stockChartState.selectedDate = '';
        stockChartState.pinnedDate = '';
        stockChartState.dailyBars = null;
        stockChartState.dailyCount = DAILY_LIMIT;
        stockChartState.dailyDragging = false;
        stockChartState.suppressDailyClick = false;
        stockChartState.dailyScroll = null;
        stockChartState.showChipMove = false;
        stockChartState.chipGeom = null;
        stockChartState.chipGeomKey = '';
        closeStockDayChart();
        stockChartState.tab = 'minute';
        stockDailyState.requestId += 1;
        stockDailyState.data = null;
        stockDailyState.loading = false;
        stockDailyState.error = '';
        stockF10State.requestId += 1;
        stockF10State.code = '';
        stockF10State.data = null;
        stockF10State.loading = false;
        stockF10State.error = '';
        var cached = stockDailyCache[String(code)];
        if (cached) {
          stockDailyState.data = cached.data;
          stockChartState.dailyBars = stockDailyBars(cached.data);
          defaultStockSelectedDate();
        }
        el('stockCodeInput').value = String(code);
        renderStockChart();
        loadStockChart();
      } else {
        chartStateClear('输入股票代码后加载，或直接点击连板天梯中的个股。');
      }
    }

    function closeStockChart() {
      closeStockDayChart();
      el('stockModal').hidden = true;
      document.body.classList.remove('chart-open');
    }

    var stockCodeCache = {};

    function showStockChartNotice(message) {
      el('stockModal').hidden = false;
      document.body.classList.add('chart-open');
      chartStateClear('');
      el('stockModalBody').innerHTML = '<div class="stock-chart-note">'
        + escapeHtml(message) + '</div>';
    }

    function resolveStockCode(rawName) {
      var name = String(rawName || '').trim();
      if (!name) return Promise.reject(new Error('请输入股票代码或名称'));
      if (stockCodeCache[name]) {
        return Promise.resolve({ code: stockCodeCache[name], name: name });
      }
      return requestJson(
        '/api/stock-symbol?name=' + encodeURIComponent(name),
        null,
        10000,
        '代码查询超时'
      ).then(function (data) {
        if (!data || !data.code) throw new Error('未返回股票代码');
        stockCodeCache[name] = data.code;
        return { code: data.code, name: data.name || name };
      });
    }

    function openStockByName(rawName) {
      var name = String(rawName || '').trim();
      if (!name || isEmptyValue(name)) return;
      if (stockCodeCache[name]) {
        openStockChart(stockCodeCache[name], name);
        return;
      }
      resolveStockCode(name).then(function (hit) {
        openStockChart(hit.code, hit.name || name);
      }).catch(function (error) {
        showStockChartNotice('无法打开「' + name + '」分时：'
          + (error instanceof Error ? error.message : String(error)));
      });
    }
  /* ---------- 弹层 DOM ---------- */

  function ensureModal() {
    if (el('stockModal')) return;
    var host = document.createElement('div');
    host.innerHTML = '<div class="stock-modal" id="stockModal" hidden>'
      + '<div class="stock-modal-backdrop" data-chart-close="1"></div>'
      + '<div class="stock-modal-panel" role="dialog" aria-modal="true" aria-labelledby="stockModalTitle">'
      + '<div class="stock-modal-head">'
      + '<div class="stock-modal-title">'
      + '<span id="stockModalTitle">个股走势</span>'
      + '<span class="stock-modal-sub" id="stockModalSub">分时 '
      + Math.round(INTRADAY_REFRESH_MS / 1000) + ' 秒 · 现价 '
      + Math.round(QUOTE_REFRESH_MS / 1000) + ' 秒 · 日K / 筹码 / F10 分页</span>'
      + '</div>'
      + '<div class="stock-modal-tools">'
      + '<input class="date-input stock-code-input" id="stockCodeInput" type="text" maxlength="32"'
      + ' placeholder="代码或名称，如 600000 / 联特科技" autocomplete="off" />'
      + '<button class="refresh-btn" id="stockLoadBtn" type="button">加载</button>'
      + '<button class="chart-close" id="stockModalClose" type="button" aria-label="关闭">×</button>'
      + '</div></div>'
      + '<div class="stock-modal-meta" id="stockModalMeta"></div>'
      + '<div class="stock-modal-body" id="stockModalBody"></div>'
      + '</div></div>'
      + '<div class="stock-day-modal" id="stockDayModal" hidden>'
      + '<div class="stock-day-backdrop" data-day-close="1"></div>'
      + '<div class="stock-day-panel" role="dialog" aria-modal="true" aria-labelledby="stockDayTitle">'
      + '<div class="stock-day-head">'
      + '<span class="stock-day-title" id="stockDayTitle">历史分时</span>'
      + '<button class="stock-day-close" id="stockDayClose" type="button" aria-label="关闭">×</button>'
      + '</div>'
      + '<div class="stock-day-body" id="stockDayBody"></div>'
      + '</div></div>';
    while (host.firstChild) document.body.appendChild(host.firstChild);
  }

  function bindChartEvents() {
    if (el('chartBtn')) {
      el('chartBtn').addEventListener('click', function () { openStockChart('', ''); });
    }
    if (el('stockLoadBtn')) {
      el('stockLoadBtn').addEventListener('click', function () { loadStockChart(); });
    }
    if (el('stockCodeInput')) {
      el('stockCodeInput').addEventListener('keydown', function (event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          loadStockChart();
        }
      });
    }
    if (el('stockModalClose')) {
      el('stockModalClose').addEventListener('click', closeStockChart);
    }
    if (el('stockModal')) {
      el('stockModal').addEventListener('click', function (event) {
        if (event.target && event.target.getAttribute('data-chart-close')) closeStockChart();
      });
    }
    if (el('stockDayClose')) {
      el('stockDayClose').addEventListener('click', closeStockDayChart);
    }
    if (el('stockDayModal')) {
      el('stockDayModal').addEventListener('click', function (event) {
        if (event.target && event.target.getAttribute('data-day-close')) closeStockDayChart();
      });
    }
    document.addEventListener('keydown', function (event) {
      if (event.key !== 'Escape') return;
      if (el('stockDayModal') && !el('stockDayModal').hidden) {
        closeStockDayChart();
        return;
      }
      if (el('stockModal') && !el('stockModal').hidden) closeStockChart();
    });
    var lastIntraday = 0;
    var lastQuote = 0;
    setInterval(function () {
      var now = Date.now();
      if (now - lastIntraday >= INTRADAY_REFRESH_MS) {
        lastIntraday = now;
        if (el('stockModal') && !el('stockModal').hidden && stockChartState.code
          && !stockChartState.loading && document.visibilityState !== 'hidden') {
          loadStockChart(true);
        }
      }
      if (now - lastQuote >= QUOTE_REFRESH_MS) {
        lastQuote = now;
        if (el('stockModal') && !el('stockModal').hidden
          && document.visibilityState !== 'hidden') {
          refreshStockQuote();
        }
      }
    }, 1000);
  }

  window.StockChart = {
    configure: configure,
    open: openStockChart,
    openByName: openStockByName,
    close: closeStockChart,
    load: loadStockChart,
    isOpen: function () { return Boolean(el('stockModal')) && !el('stockModal').hidden; }
  };

  function init() {
    ensureModal();
    bindChartEvents();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
