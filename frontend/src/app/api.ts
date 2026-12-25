import { Injectable, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { catchError, firstValueFrom, throwError } from 'rxjs';

export interface Envelope<T> {
  data: T;
  meta: Record<string, any>;
  request_id: string;
}
export interface User {
  id: number;
  email: string;
  role: string;
}
export interface Candle {
  open_time: string;
  end_time: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
  closed: boolean;
}
export interface Indicators {
  ema20: string;
  ema50: string;
  ema50_previous: string;
  rsi14: string;
  atr14: string;
  relative_volume: string | null;
}
export interface Reason {
  rule_code: string;
  actual_value: string | null;
  operator: string;
  threshold: string | string[];
  passed: boolean;
}
export interface Decision {
  id: number;
  snapshot_id: number;
  strategy_version: string;
  evaluation_version: string;
  execution_mode: string;
  direction: string;
  reference_open_time: string;
  reference_price: string;
  market_as_of: string;
  generated_at: string;
  received_at: string;
  target_at: string;
  late: boolean;
  effective: boolean;
  eligible: boolean;
  quality_status: string;
  evaluation_status: string;
  evaluation_reason: string | null;
  evidence_status: string;
  reasons: Reason[];
  evaluation: {
    status: string;
    actual: string | null;
    correct: boolean | null;
    return_value: string | null;
    reason_code: string | null;
  } | null;
}
export interface AnalysisData {
  decision: Decision;
  snapshot: {
    id: number;
    algorithm_version: string;
    input_hash: string;
    computed_at: string;
    as_of: string;
    input_start: string;
    context: string;
    eligible: boolean;
    indicators: Indicators | null;
    input_issues: string[];
  };
  hourly: { as_of: string; context: string; eligible: boolean } | null;
  indicator_series: { open_time: string; indicators: Indicators | null }[];
  pending_input_corrections: { id: number; candle_id: number }[];
}
export function errorMessage(error: unknown): string {
  if (!(error instanceof HttpErrorResponse)) return 'Chưa thể hoàn tất yêu cầu. Vui lòng thử lại.';
  if (error.status === 401)
    return 'Email hoặc mật khẩu không đúng, hoặc tài khoản không hoạt động.';
  if (error.status === 429) return 'Bạn đã thử quá nhiều lần. Vui lòng chờ rồi thử lại.';
  if (error.status === 403) return 'Phiên xác thực đã thay đổi. Vui lòng thử lại.';
  if (error.status === 404) return 'Không tìm thấy dữ liệu hoặc bạn không có quyền truy cập.';
  if (error.status === 409)
    return 'Trạng thái hiện tại không cho phép thao tác. Hãy tải lại và kiểm tra phiên bản hoặc công việc.';
  if (error.status === 422) return 'Kiểm tra cặp, khung, phiên bản và khoảng thời gian đã chọn.';
  return 'Chưa kết nối được hệ thống. Vui lòng thử lại sau.';
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  readonly user = signal<User | null>(null);
  readonly ready = signal(false);
  readonly busy = signal(false);
  readonly error = signal('');
  async initialize() {
    this.ready.set(false);
    this.error.set('');
    try {
      await this.csrf();
      try {
        this.user.set(
          (await firstValueFrom(this.http.get<Envelope<User>>('/api/v1/auth/me'))).data,
        );
      } catch (e) {
        if (!(e instanceof HttpErrorResponse) || e.status !== 401) throw e;
        this.user.set(null);
      }
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.ready.set(true);
    }
  }
  private async csrf() {
    return (
      await firstValueFrom(this.http.get<Envelope<{ csrf_token: string }>>('/api/v1/auth/csrf'))
    ).data.csrf_token;
  }
  async login(email: string, password: string) {
    this.busy.set(true);
    this.error.set('');
    try {
      const csrf = await this.csrf();
      const result = await firstValueFrom(
        this.http.post<Envelope<{ user: User }>>(
          '/api/v1/auth/login',
          { email, password },
          { headers: { 'X-CSRF-Token': csrf } },
        ),
      );
      this.user.set(result.data.user);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
  async logout() {
    this.busy.set(true);
    this.error.set('');
    try {
      const csrf = await this.csrf();
      await firstValueFrom(
        this.http.post('/api/v1/auth/logout', {}, { headers: { 'X-CSRF-Token': csrf } }),
      );
      this.user.set(null);
    } catch (e) {
      if (e instanceof HttpErrorResponse && e.status === 401) this.user.set(null);
      else this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
  get<T>(path: string, params: Record<string, string | number> = {}) {
    const filtered = Object.fromEntries(Object.entries(params).filter(([, v]) => v !== ''));
    return this.http.get<Envelope<T>>('/api/v1' + path, { params: filtered }).pipe(
      catchError((e) => {
        if (e instanceof HttpErrorResponse && e.status === 401) {
          this.user.set(null);
          this.error.set('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
        }
        return throwError(() => e);
      }),
    );
  }
  read<T>(path: string, params: Record<string, string | number> = {}) {
    return firstValueFrom(this.get<T>(path, params));
  }
  async mutate<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) {
    const csrf = await this.csrf();
    try {
      return await firstValueFrom(
        this.http.request<Envelope<T>>(method, '/api/v1' + path, {
          body,
          headers: { 'X-CSRF-Token': csrf },
        }),
      );
    } catch (e) {
      if (e instanceof HttpErrorResponse && e.status === 401) this.user.set(null);
      throw e;
    }
  }
}
