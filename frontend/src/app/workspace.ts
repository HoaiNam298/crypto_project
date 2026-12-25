import { Component, inject, signal } from '@angular/core';
import { Api } from './api';
import { Dashboard } from './dashboard';
import { Research } from './research';
import { Watchlist } from './watchlist';
import { Administration } from './administration';

@Component({
  selector: 'app-workspace',
  imports: [Dashboard, Research, Watchlist, Administration],
  template: ` <header class="shell-header">
      <a class="brand" href="/">CRYPTO / ANALYSIS</a>
      <div>
        {{ api.user()?.email }} · {{ api.user()?.role }}
        <button (click)="api.logout()" [disabled]="api.busy()">Đăng xuất ↗</button>
      </div>
    </header>
    <nav aria-label="Điều hướng chính">
      @for (item of navigation; track item.id) {
        @if (item.id !== 'admin' || api.user()?.role === 'ADMIN') {
          <button [class.active]="page() === item.id" (click)="page.set(item.id)">
            {{ item.label }}
          </button>
        }
      }
    </nav>
    @switch (page()) {
      @case ('analysis') {
        <app-dashboard [selection]="selection()" />
      }
      @case ('history') {
        @defer (on immediate) {
          <app-research mode="history" (inspect)="open($event)" />
        }
      }
      @case ('backtests') {
        @defer (on immediate) {
          <app-research mode="backtests" />
        }
      }
      @case ('watchlist') {
        @defer (on immediate) {
          <app-watchlist (inspect)="open($event)" />
        }
      }
      @case ('admin') {
        @if (api.user()?.role === 'ADMIN') {
          @defer (on immediate) {
            <app-administration />
          }
        }
      }
    }`,
  styles: [
    `
      .shell-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 16px;
        padding: 18px 4%;
        background: #111b1d;
        border-bottom: 1px solid var(--border);
        font-size: 12px;
        flex-wrap: wrap;
      }
      .brand {
        font-weight: 700;
        letter-spacing: 2px;
      }
      .shell-header button {
        margin-left: 12px;
      }
      nav {
        display: flex;
        gap: 8px;
        padding: 14px 4%;
        background: #10181a;
        flex-wrap: wrap;
        border-bottom: 1px solid var(--border);
      }
      nav .active {
        color: #d1e9ad;
        border-color: #657d4b;
        background: #26342a;
      }
      @media (max-width: 600px) {
        .shell-header {
          padding: 16px;
          gap: 10px;
        }
        nav {
          padding: 12px 16px;
          gap: 6px;
        }
        nav button {
          font-size: 12px;
          padding: 8px;
        }
        .shell-header div {
          font-size: 11px;
        }
      }
    `,
  ],
})
export class Workspace {
  protected readonly api = inject(Api);
  protected readonly page = signal('analysis');
  protected readonly selection = signal<any>(null);
  protected readonly navigation = [
    { id: 'analysis', label: 'Phân tích' },
    { id: 'history', label: 'Lịch sử & hiệu quả' },
    { id: 'backtests', label: 'Backtest' },
    { id: 'watchlist', label: 'Theo dõi' },
    { id: 'admin', label: 'Quản trị' },
  ];
  protected open(value: any) {
    this.selection.set(value);
    this.page.set('analysis');
  }
}
