import { RunAs } from '../../core/run-as/run-as';
import type { RunAsSelection } from '../../core/run-as.domain';
import { ChangeDetectionStrategy, Component, computed, inject, linkedSignal, output, signal } from '@angular/core';
import { apply, form } from '@angular/forms/signals';
import { createRefusalState, submitForm } from 'fleet/forms';
import { injectMeQuery } from '../../core/auth/me.query';
import { ProjectLens } from '../../core/project-lens';
import { injectProjectDomainsQuery } from '../../core/projects.query';
import { injectDomainUrgenciesQuery } from '../../core/urgencies.query';
import { EMPTY_NEW_HUB_ITEM_DRAFT, type NewHubItemDraft, startingDraft } from './new-hub-item.domain';
import { newHubItemRules } from './new-hub-item.form';
import { defaultUrgencyId, ingestAllowed, ingestProjects, projectOptions, urgencyOptions, validIngestTarget } from './new-hub-item.model';
import { injectNewHubItemService } from './new-hub-item.service';
import { NewHubItemView } from './new-hub-item-view';

@Component({
  selector: 'app-new-hub-item',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NewHubItemView, RunAs],
  templateUrl: './new-hub-item-container.html',
})
export class NewHubItem {
  readonly created = output<string>();
  private readonly me = injectMeQuery();
  protected readonly lens = inject(ProjectLens);
  private readonly projects = injectProjectDomainsQuery();
  private readonly urgencies = injectDomainUrgenciesQuery();
  private readonly service = injectNewHubItemService();
  private readonly writableProjects = computed(() =>
    ingestProjects(this.me.data(), this.projects.data() ?? []),
  );
  protected readonly allowed = computed(() => ingestAllowed(this.me.data(), this.lens.slug(), this.writableProjects()));
  protected readonly projectOptions = computed(() => projectOptions(this.writableProjects()));
  protected readonly urgencyOptions = computed(() => urgencyOptions(this.urgencies.data() ?? []));
  protected readonly open = signal(false);
  private readonly refusal = createRefusalState<NewHubItemDraft>();
  protected readonly form = form(signal<NewHubItemDraft>(EMPTY_NEW_HUB_ITEM_DRAFT), (p) => {
    apply(p, newHubItemRules);
    apply(p, this.refusal.schema);
  });

  protected readonly runAs = linkedSignal<string, RunAsSelection | undefined>({
    source: () => this.form.project().value(),
    computation: () => undefined,
  });

  protected start(): void {
    if (this.form().submitting()) return;
    const urgency = defaultUrgencyId(this.urgencies.data());
    this.refusal.clear();
    this.form().reset(startingDraft(this.lens.slug(), urgency));
    this.runAs.set(undefined);
    this.open.set(true);
  }

  protected close(): void {
    if (!this.form().submitting()) this.open.set(false);
  }

  protected async submit(): Promise<void> {
    const project = this.form.project().value();
    const slug = this.lens.slug();
    if (!this.allowed() || !validIngestTarget(project, slug, this.writableProjects())) return;
    await submitForm(
      this.form,
      (draft) =>
        this.service.create(draft, (chunkId) => {
          this.open.set(false);
          this.created.emit(chunkId);
        }, this.runAs()),
      { refusalState: this.refusal },
    );
  }
}
