/**
 * Slows password guessing: after `maxFailures` wrong passwords for one user name within `windowS`
 * seconds that name is locked until the window ends, and across all names `maxTotal` failures in the
 * window lock every sign-in (a stranger trying many names). In memory, so a restart clears it; the
 * clock is a parameter so tests need no timers.
 */
export class LoginThrottle {
  private byName = new Map<string, { fails: number; since: number }>();
  private total = { fails: 0, since: 0 };

  constructor(
    private readonly maxFailures = 5,
    private readonly maxTotal = 30,
    private readonly windowS = 300,
  ) {}

  private fresh(entry: { fails: number; since: number }, nowS: number) {
    if (nowS - entry.since >= this.windowS) {
      entry.fails = 0;
      entry.since = nowS;
    }
    return entry;
  }

  blocked(name: string, nowS: number): boolean {
    const total = this.fresh(this.total, nowS);
    const one = this.byName.get(name);
    return total.fails >= this.maxTotal || (one !== undefined && this.fresh(one, nowS).fails >= this.maxFailures);
  }

  failed(name: string, nowS: number): void {
    this.fresh(this.total, nowS).fails += 1;
    const one = this.fresh(this.byName.get(name) ?? { fails: 0, since: nowS }, nowS);
    one.fails += 1;
    this.byName.set(name, one);
    if (this.byName.size > 1000) this.byName.clear(); // names are attacker-chosen: keep memory bounded
  }

  succeeded(name: string): void {
    this.byName.delete(name);
  }
}

export const loginThrottle = new LoginThrottle();
