import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output } from '@angular/core';
import { injectOptionalFlags } from 'fleet/core';
import type { RunAsCurrent, RunAsSelection } from '../run-as.domain';
import { KitSelect } from 'fleet/kit/select';
import { injectRunAsChoices, injectRunAsSteps } from './run-as.query';
import { savedOption, selectedRequest } from './run-as.model';

@Component({
  selector: 'app-run-as',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitSelect],
  templateUrl: './run-as.html',
})
export class RunAs {
  readonly projectId = input.required<string>();
  readonly graph = input.required<string | readonly string[] | null>();
  readonly current = input<RunAsCurrent | null>();
  readonly editable = input(true);
  readonly chosen = output<RunAsSelection>();

  private readonly flags = injectOptionalFlags();
  protected readonly enabled = computed(() => this.flags?.on('agent-access') ?? false);
  private readonly project = computed(() => (this.enabled() && this.editable() && this.projectId()) || '');
  protected readonly choices = this.flags && injectRunAsChoices(this.project);
  protected readonly steps = this.flags && injectRunAsSteps(this.graph, this.project);
  protected readonly saved = computed(() => savedOption(this.current()));
  protected readonly selection = linkedSignal({
    source: () => ({ project: this.project(), saved: this.saved()?.value }),
    computation: ({ saved }) => saved ?? 'builder',
  });

  protected choose(value: string): void {
    const request = selectedRequest(this.choices?.data(), value);
    if (!request) return;
    this.selection.set(value);
    this.chosen.emit(request);
  }
}
