import { createEffect, createMemo, createSignal, Show } from 'solid-js'
import { A } from '@solidjs/router'
import { Button, buttonVariants } from '../../components/ui/button'
import {
  TextField,
  TextFieldInput,
  TextFieldLabel,
} from '../../components/ui/text-field'
import { listCategories, type Category } from '../../lib/adminApi'
import { listLibrary, type LibraryEntrySummary } from '../../lib/libraryApi'
import { Icon } from '../../components/ui/icon'
import { SectionCard } from '../../components/ui/section-card'
import { SmallStatBadge } from '../../components/ui/small-stat-badge'
import { useI18n } from '../../lib/i18n'

export function StudentLibrary() {
  const { t, formatDate } = useI18n()
  const [items, setItems] = createSignal<LibraryEntrySummary[]>([])
  const [categories, setCategories] = createSignal<Category[]>([])
  const [loading, setLoading] = createSignal(true)
  const [error, setError] = createSignal<string | null>(null)
  const [filters, setFilters] = createSignal({
    categoryId: '',
    q: '',
  })

  const categoryLookup = createMemo(() => {
    const map = new Map<string, string>()
    for (const category of categories()) {
      map.set(category.id, category.name)
    }
    return map
  })

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const [libraryData, categoriesData] = await Promise.all([
        listLibrary({
          categoryId: filters().categoryId || undefined,
          q: filters().q || undefined,
          limit: 100,
        }),
        listCategories(),
      ])
      setItems(libraryData.items)
      setCategories(categoriesData.items)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }

  createEffect(() => {
    void load()
  })

  const statusLabel = (status?: string) => {
    if (!status) return ''
    if (status === 'draft') return t('common.status.draft')
    if (status === 'published') return t('common.status.published')
    return status
  }

  return (
    <section class="space-y-6">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="student-page-title">{t('student.library.title')}</h2>
        <Button variant="outline" onClick={() => void load()}>
          {t('common.refresh')}
        </Button>
      </div>

      <SectionCard
        title={t('common.filters')}
        description={t('student.library.filtersDescription')}
      >
        <div class="grid gap-4 lg:grid-cols-[1.2fr_240px_auto] lg:items-end">
          <TextField>
            <TextFieldLabel for="library-search">{t('common.search')}</TextFieldLabel>
            <TextFieldInput
              id="library-search"
              value={filters().q}
              onInput={(e) => setFilters({ ...filters(), q: e.currentTarget.value })}
              placeholder={t('student.library.searchPlaceholder')}
            />
          </TextField>
          <div class="grid gap-2">
            <label class="st-label" for="library-category">
              {t('common.category')}
            </label>
            <select
              id="library-category"
              class="st-field"
              value={filters().categoryId}
              onChange={(e) =>
                setFilters({ ...filters(), categoryId: e.currentTarget.value })
              }
            >
              <option value="">{t('common.allCategories')}</option>
              {categories().map((category) => (
                <option value={category.id}>{category.name}</option>
              ))}
            </select>
          </div>
          <Button onClick={() => void load()}>{t('common.apply')}</Button>
        </div>
        <div class="mt-4 flex flex-wrap gap-2">
          <Show when={filters().categoryId}>
            <SmallStatBadge class="bg-card">
              {categoryLookup().get(filters().categoryId) || filters().categoryId}
            </SmallStatBadge>
          </Show>
          <Button
            variant="outline"
            onClick={() => setFilters({ categoryId: '', q: '' })}
          >
            {t('common.clear')}
          </Button>
        </div>
      </SectionCard>

      <Show when={error()}>
        <div class="student-callout student-callout--error text-sm">
          {error()}
        </div>
      </Show>

      <SectionCard title={t('common.entries')}>
        <Show when={!loading()} fallback={<div class="text-sm">{t('common.loading')}</div>}>
          <div class="grid gap-3 md:grid-cols-2">
            {items().map((entry) => (
              <div class="st-course student-list-card p-4">
                <div class="flex items-start gap-4">
                  <div
                    role="img"
                    aria-label={t('student.library.entryThumbnailAlt')}
                    class="flex size-12 flex-none items-center justify-center rounded-md bg-[var(--st-red-soft)] text-[var(--st-red-on-soft)]"
                  >
                    <Icon name="local_library" class="text-2xl" />
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="text-xs text-muted-foreground">
                      {categoryLookup().get(entry.categoryId) || entry.categoryId}
                    </div>
                    <div class="truncate text-sm font-semibold">{entry.title}</div>
                    <div class="mt-1 truncate text-xs text-muted-foreground">
                      {(categoryLookup().get(entry.categoryId) || entry.categoryId) +
                        (entry.status ? ` · ${statusLabel(entry.status)}` : '')}
                    </div>
                    <div class="mt-1 text-xs text-muted-foreground">
                      {t('student.library.updated', {
                        date: formatDate(entry.updatedAt),
                      })}
                    </div>
                    <div class="mt-3 flex items-center justify-between">
                      <A
                        href={`/student/library/${entry.id}`}
                        class={buttonVariants({ size: 'sm' })}
                      >
                        {t('common.open')}
                      </A>
                      <span class="text-xs text-muted-foreground">
                        {t('common.view')}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
          <Show when={items().length === 0}>
            <div class="mt-4 text-sm text-muted-foreground">
              {t('student.library.empty')}
            </div>
          </Show>
        </Show>
      </SectionCard>
    </section>
  )
}
