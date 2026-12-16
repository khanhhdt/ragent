import { useState } from "react";
import { Calendar, FileText, FolderKanban, Layers, Search, Tag, Users, X } from "lucide-react";
import type { DocumentRow, Facets } from "@/lib/types";
import { cn, formatDocumentCategory, formatMediaType, toggleItem } from "@/lib/utils";
import { Input, Select } from "@/components/ui/input";

export interface FilterState {
  documentIds: string[];
  categories: string[];
  tags: string[];
  tagsMatch: "any" | "all";
  departments: string[];
  sourceIds: string[];
  mediaTypes: string[];
  effectiveFrom: string;
  effectiveTo: string;
}

export const EMPTY_FILTERS: FilterState = {
  documentIds: [],
  categories: [],
  tags: [],
  tagsMatch: "any",
  departments: [],
  sourceIds: [],
  mediaTypes: [],
  effectiveFrom: "",
  effectiveTo: "",
};

export function countActiveFilters(state: FilterState): number {
  return (
    (state.documentIds.length ? 1 : 0) +
    (state.categories.length ? 1 : 0) +
    (state.tags.length ? 1 : 0) +
    (state.departments.length ? 1 : 0) +
    (state.sourceIds.length ? 1 : 0) +
    (state.mediaTypes.length ? 1 : 0) +
    (state.effectiveFrom || state.effectiveTo ? 1 : 0)
  );
}

export function ActiveFilterPills({
  docs,
  value,
  onChange,
  className,
}: {
  docs: DocumentRow[];
  value: FilterState;
  onChange: (next: FilterState) => void;
  className?: string;
}) {
  const docTitleById = new Map(docs.map((d) => [d.id, d.title]));
  const pills: { key: string; label: string; remove: () => void }[] = [];

  for (const id of value.documentIds) {
    pills.push({
      key: `doc-${id}`,
      label: `Tài liệu: ${docTitleById.get(id) || id.slice(0, 8)}`,
      remove: () => onChange({ ...value, documentIds: value.documentIds.filter((item) => item !== id) }),
    });
  }
  for (const category of value.categories) {
    pills.push({
      key: `cat-${category}`,
      label: `Phân loại: ${formatDocumentCategory(category)}`,
      remove: () => onChange({ ...value, categories: value.categories.filter((item) => item !== category) }),
    });
  }
  for (const tag of value.tags) {
    pills.push({
      key: `tag-${tag}`,
      label: value.tagsMatch === "all" && value.tags.length > 1 ? `#${tag} (tất cả)` : `#${tag}`,
      remove: () => onChange({ ...value, tags: value.tags.filter((item) => item !== tag) }),
    });
  }
  for (const dept of value.departments) {
    pills.push({
      key: `dept-${dept}`,
      label: `Phòng ban: ${dept}`,
      remove: () => onChange({ ...value, departments: value.departments.filter((item) => item !== dept) }),
    });
  }
  for (const src of value.sourceIds) {
    pills.push({
      key: `src-${src}`,
      label: `Nguồn: ${src}`,
      remove: () => onChange({ ...value, sourceIds: value.sourceIds.filter((item) => item !== src) }),
    });
  }
  for (const mt of value.mediaTypes) {
    pills.push({
      key: `mt-${mt}`,
      label: `Định dạng: ${formatMediaType(mt)}`,
      remove: () => onChange({ ...value, mediaTypes: value.mediaTypes.filter((item) => item !== mt) }),
    });
  }
  if (value.effectiveFrom) {
    pills.push({
      key: "date-from",
      label: `Hiệu lực từ ${value.effectiveFrom}`,
      remove: () => onChange({ ...value, effectiveFrom: "" }),
    });
  }
  if (value.effectiveTo) {
    pills.push({
      key: "date-to",
      label: `Hiệu lực đến ${value.effectiveTo}`,
      remove: () => onChange({ ...value, effectiveTo: "" }),
    });
  }

  if (pills.length === 0) return null;

  return (
    <div className={cn("mt-3 flex flex-wrap items-center gap-1.5", className)} aria-label="Bộ lọc đang áp dụng">
      <span className="text-xs font-medium text-muted-foreground">Đang lọc:</span>
      {pills.map((pill) => (
        <span
          key={pill.key}
          className="inline-flex max-w-[260px] items-center gap-1 rounded-full border border-border bg-muted px-2.5 py-0.5 text-xs font-medium text-foreground"
        >
          <span className="truncate">{pill.label}</span>
          <button
            type="button"
            onClick={pill.remove}
            aria-label={`Bỏ lọc ${pill.label}`}
            className="cursor-pointer rounded-full p-0.5 text-muted-foreground hover:bg-background hover:text-foreground"
          >
            <X className="h-3 w-3" />
          </button>
        </span>
      ))}
    </div>
  );
}

function FilterChip({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
        selected
          ? "border-primary bg-primary text-primary-foreground shadow-2xs"
          : "border-border bg-card text-foreground/85 hover:border-primary/40 hover:bg-accent/50",
      )}
    >
      {children}
    </button>
  );
}

export function FilterBar({
  docs,
  facets,
  value,
  onChange,
  className,
}: {
  docs: DocumentRow[];
  facets: Facets;
  value: FilterState;
  onChange: (next: FilterState) => void;
  className?: string;
}) {
  const [docSearch, setDocSearch] = useState("");
  const visibleDocs = docSearch.trim()
    ? docs.filter((d) => d.title.toLowerCase().includes(docSearch.trim().toLowerCase()))
    : docs;

  return (
    <div className={cn("grid gap-4 rounded-xl border border-border bg-muted/45 p-4 text-sm", className)}>
      {docs.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <FileText className="h-3.5 w-3.5" /> Tài liệu cụ thể ({value.documentIds.length}/{docs.length})
            </span>
            {docs.length > 6 && (
              <div className="relative w-52">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  value={docSearch}
                  onChange={(e) => setDocSearch(e.target.value)}
                  placeholder="Lọc tên tài liệu…"
                  className="h-7 pl-8 text-xs"
                />
              </div>
            )}
          </div>
          <div className="flex max-h-28 flex-wrap gap-1.5 overflow-y-auto pr-1">
            {visibleDocs.map((doc) => (
              <FilterChip
                key={doc.id}
                selected={value.documentIds.includes(doc.id)}
                onClick={() => onChange({ ...value, documentIds: toggleItem(value.documentIds, doc.id) })}
              >
                <span className="max-w-[220px] truncate">{doc.title}</span>
              </FilterChip>
            ))}
          </div>
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        {facets.categories.length > 0 && (
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <FolderKanban className="h-3.5 w-3.5" /> Phân loại
            </span>
            <div className="flex flex-wrap gap-1.5">
              {facets.categories.map((category) => (
                <FilterChip
                  key={category}
                  selected={value.categories.includes(category)}
                  onClick={() => onChange({ ...value, categories: toggleItem(value.categories, category) })}
                >
                  {formatDocumentCategory(category)}
                </FilterChip>
              ))}
            </div>
          </div>
        )}

        {facets.tags.length > 0 && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
                <Tag className="h-3.5 w-3.5" /> Thẻ
              </span>
              <Select
                aria-label="Chế độ khớp thẻ"
                value={value.tagsMatch}
                onChange={(e) => onChange({ ...value, tagsMatch: e.target.value as "any" | "all" })}
                className="h-7 w-auto px-2 py-0 text-xs"
              >
                <option value="any">Khớp bất kỳ</option>
                <option value="all">Khớp tất cả</option>
              </Select>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {facets.tags.map((tag) => (
                <FilterChip
                  key={tag}
                  selected={value.tags.includes(tag)}
                  onClick={() => onChange({ ...value, tags: toggleItem(value.tags, tag) })}
                >
                  #{tag}
                </FilterChip>
              ))}
            </div>
          </div>
        )}

        {facets.departments.length > 0 && (
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <Users className="h-3.5 w-3.5" /> Phòng ban
            </span>
            <div className="flex flex-wrap gap-1.5">
              {facets.departments.map((dept) => (
                <FilterChip
                  key={dept}
                  selected={value.departments.includes(dept)}
                  onClick={() => onChange({ ...value, departments: toggleItem(value.departments, dept) })}
                >
                  {dept}
                </FilterChip>
              ))}
            </div>
          </div>
        )}

        {(facets.source_ids.length > 0 || facets.media_types.length > 0) && (
          <div className="space-y-2.5">
            {facets.source_ids.length > 0 && (
              <div className="space-y-1.5">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
                  <Layers className="h-3.5 w-3.5" /> Nguồn đồng bộ
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {facets.source_ids.map((src) => (
                    <FilterChip
                      key={src}
                      selected={value.sourceIds.includes(src)}
                      onClick={() => onChange({ ...value, sourceIds: toggleItem(value.sourceIds, src) })}
                    >
                      {src}
                    </FilterChip>
                  ))}
                </div>
              </div>
            )}
            {facets.media_types.length > 0 && (
              <div className="space-y-1.5">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
                  <FileText className="h-3.5 w-3.5" /> Định dạng
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {facets.media_types.map((mt) => (
                    <FilterChip
                      key={mt}
                      selected={value.mediaTypes.includes(mt)}
                      onClick={() => onChange({ ...value, mediaTypes: toggleItem(value.mediaTypes, mt) })}
                    >
                      {formatMediaType(mt)}
                    </FilterChip>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="space-y-1.5 border-t border-border/70 pt-3">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
          <Calendar className="h-3.5 w-3.5" /> Ngày hiệu lực
        </span>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="w-16 shrink-0">Từ ngày</span>
            <Input
              type="date"
              value={value.effectiveFrom}
              onChange={(e) => onChange({ ...value, effectiveFrom: e.target.value })}
              className="h-8 text-xs"
            />
          </label>
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="w-16 shrink-0">Đến ngày</span>
            <Input
              type="date"
              value={value.effectiveTo}
              onChange={(e) => onChange({ ...value, effectiveTo: e.target.value })}
              className="h-8 text-xs"
            />
          </label>
        </div>
      </div>
    </div>
  );
}
