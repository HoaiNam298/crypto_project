import {
  AfterViewInit,
  Component,
  ElementRef,
  Input,
  OnChanges,
  OnDestroy,
  ViewChild,
  signal,
} from '@angular/core';
import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  TickMarkType,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { AnalysisData, Candle } from './api';

@Component({
  selector: 'app-price-chart',
  template: ` <div class="ohlc" aria-live="off">{{ legend() }}</div>
    <div
      #host
      class="chart"
      role="img"
      [attr.aria-label]="'Biểu đồ nến ' + symbol + ' ' + interval + ', có thể kéo và thu phóng'"
    ></div>
    <div class="attribution">
      <span>UTC+7 · nến vàng: chưa đóng · EMA từ snapshot đã lưu</span
      ><a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer"
        >TradingView Lightweight Charts™ · Copyright (с) 2025 TradingView, Inc.</a
      >
    </div>`,
  styles: [
    `
      .chart {
        height: 385px;
        width: 100%;
        min-width: 0;
      }
      .ohlc {
        font:
          11px ui-monospace,
          monospace;
        color: #95a6a4;
        min-height: 32px;
        padding: 8px 16px;
        overflow: hidden;
        white-space: normal;
        overflow-wrap: anywhere;
      }
      .attribution {
        padding: 10px 16px;
        display: flex;
        justify-content: space-between;
        gap: 10px;
        color: #95a6a4;
        font-size: 10px;
        flex-wrap: wrap;
      }
      .attribution a {
        color: #a9b9b5;
      }
      @media (max-width: 600px) {
        .chart {
          height: 310px;
        }
        .ohlc {
          font-size: 10px;
        }
      }
    `,
  ],
})
export class PriceChart implements AfterViewInit, OnChanges, OnDestroy {
  @Input() symbol = 'BTCUSDT';
  @Input() interval = '15m';
  @Input() candles: Candle[] = [];
  @Input() points: AnalysisData['indicator_series'] = [];
  @ViewChild('host') host!: ElementRef<HTMLDivElement>;
  protected readonly legend = signal('Di chuyển trên biểu đồ để xem OHLCV');
  private chart?: IChartApi;
  private price?: ISeriesApi<'Candlestick'>;
  private volume?: ISeriesApi<'Histogram'>;
  private fast?: ISeriesApi<'Line'>;
  private slow?: ISeriesApi<'Line'>;
  private drawn = false;
  private hoverTime?: Time;
  private stamp(value: string) {
    return Math.floor(Date.parse(value) / 1000) as UTCTimestamp;
  }
  private time(time: Time, full = true) {
    return typeof time === 'number'
      ? new Intl.DateTimeFormat('vi-VN', {
          timeZone: 'Asia/Bangkok',
          hour: '2-digit',
          minute: '2-digit',
          ...(full ? ({ day: '2-digit', month: '2-digit' } as const) : {}),
        }).format(new Date(time * 1000))
      : '';
  }
  ngAfterViewInit() {
    this.chart = createChart(this.host.nativeElement, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: '#151d20' },
        textColor: '#95a6a4',
        fontSize: 10,
        attributionLogo: true,
      },
      grid: { vertLines: { color: '#202c2f' }, horzLines: { color: '#202c2f' } },
      rightPriceScale: { borderColor: '#283437' },
      timeScale: {
        borderColor: '#283437',
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (t: Time, kind: TickMarkType) => {
          if (
            typeof t === 'number' &&
            [TickMarkType.DayOfMonth, TickMarkType.Month, TickMarkType.Year].includes(kind)
          ) {
            return new Intl.DateTimeFormat('vi-VN', {
              timeZone: 'Asia/Bangkok',
              day: '2-digit',
              month: '2-digit',
            }).format(new Date(t * 1000));
          }
          return this.time(t, false);
        },
      },
      localization: { locale: 'vi-VN', timeFormatter: (t: Time) => this.time(t) },
    });
    this.price = this.chart.addSeries(CandlestickSeries, {
      upColor: '#74c7b0',
      downColor: '#ec949a',
      borderVisible: false,
      wickUpColor: '#74c7b0',
      wickDownColor: '#ec949a',
    });
    this.fast = this.chart.addSeries(LineSeries, {
      color: '#dfc68c',
      lineWidth: 1,
      title: 'EMA20',
      priceLineVisible: false,
      lastValueVisible: false,
    });
    this.slow = this.chart.addSeries(LineSeries, {
      color: '#9bade0',
      lineWidth: 1,
      title: 'EMA50',
      priceLineVisible: false,
      lastValueVisible: false,
    });
    this.volume = this.chart.addSeries(
      HistogramSeries,
      { priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false },
      1,
    );
    this.chart.panes()[1].setHeight(75);
    this.chart.subscribeCrosshairMove((event) => {
      this.hoverTime = event.time;
      const item = this.candles.find((c) => this.stamp(c.open_time) === event.time);
      if (item) this.describe(item);
      else if (this.candles.length) this.describe(this.candles[this.candles.length - 1]);
    });
    this.render();
  }
  private describe(c: Candle) {
    this.legend.set(
      `${this.time(this.stamp(c.open_time))}  O ${c.open}  H ${c.high}  L ${c.low}  C ${c.close}  V ${c.volume}${c.closed ? '' : '  · CHƯA ĐÓNG'}`,
    );
  }
  ngOnChanges() {
    this.render();
  }
  private render() {
    if (!this.chart || !this.price || !this.volume) return;
    const range = this.chart.timeScale().getVisibleLogicalRange();
    const realtime = this.chart.timeScale().scrollPosition() < 2;
    this.price.setData(
      this.candles.map((c) => ({
        time: this.stamp(c.open_time),
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
        ...(!c.closed ? { color: '#e3bc78', wickColor: '#e3bc78', borderColor: '#e3bc78' } : {}),
      })),
    );
    this.volume.setData(
      this.candles.map((c) => ({
        time: this.stamp(c.open_time),
        value: Number(c.volume),
        color: !c.closed
          ? '#e3bc7870'
          : Number(c.close) >= Number(c.open)
            ? '#74c7b050'
            : '#ec949a50',
      })),
    );
    const saved = new Map(this.points.map((p) => [p.open_time, p.indicators]));
    for (const [key, series] of [
      ['ema20', this.fast],
      ['ema50', this.slow],
    ] as const) {
      series?.setData(
        this.candles.map((c) => {
          const v = saved.get(c.open_time)?.[key];
          return v == null
            ? { time: this.stamp(c.open_time) }
            : { time: this.stamp(c.open_time), value: Number(v) };
        }),
      );
    }
    if (!this.drawn && this.candles.length) {
      this.chart.timeScale().fitContent();
      this.drawn = true;
    } else if (range) {
      this.chart.timeScale().setVisibleLogicalRange(range);
      if (realtime) this.chart.timeScale().scrollToRealTime();
    }
    if (this.candles.length)
      this.describe(
        this.candles.find((c) => this.stamp(c.open_time) === this.hoverTime) ??
          this.candles[this.candles.length - 1],
      );
  }
  ngOnDestroy() {
    this.chart?.remove();
  }
}
