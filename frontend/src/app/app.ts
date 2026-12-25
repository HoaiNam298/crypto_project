import { Component, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from './api';
import { Workspace } from './workspace';
@Component({
  selector: 'app-root',
  imports: [FormsModule, Workspace],
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App {
  protected readonly api = inject(Api);
  protected email = '';
  protected password = '';
  constructor() {
    void this.api.initialize();
  }
  protected async login() {
    if (this.api.busy() || !this.email || !this.password) return;
    try {
      await this.api.login(this.email, this.password);
    } finally {
      this.password = '';
    }
  }
}
