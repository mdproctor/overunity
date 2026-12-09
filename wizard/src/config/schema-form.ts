import { LitElement, html, css, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';

export interface JSONSchema {
  properties?: Record<string, any>;
  required?: string[];
  oneOf?: JSONSchema[];
  [key: string]: any;
}

export interface FieldDescriptor {
  key: string;
  type: string;
  format?: string;
  title: string;
  required: boolean;
  value: unknown;
  enumValues?: string[];
  defaultValue?: unknown;
  itemType?: string;
}

export function selectOneOfVariant(
  schema: JSONSchema,
  discriminatorKey: string,
  discriminatorValue: string,
): JSONSchema | undefined {
  if (!schema.oneOf) return undefined;
  return schema.oneOf.find(
    variant => variant.properties?.[discriminatorKey]?.const === discriminatorValue,
  );
}

export function renderSchemaFields(
  schema: JSONSchema,
  config: Record<string, unknown>,
): FieldDescriptor[] {
  const props = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const fields: FieldDescriptor[] = [];

  for (const [key, prop] of Object.entries(props)) {
    if (prop.const !== undefined) continue;
    fields.push({
      key,
      type: prop.type ?? 'string',
      format: prop.format,
      title: prop.title ?? key,
      required: required.has(key),
      value: config[key],
      enumValues: prop.enum,
      defaultValue: prop.default,
      itemType: prop.items?.type,
    });
  }

  return fields;
}

@customElement('schema-form')
export class SchemaForm extends LitElement {
  @property({ attribute: false }) schema: JSONSchema = {};
  @property({ attribute: false }) config: Record<string, unknown> = {};
  @property() discriminatorKey = '';

  static override styles = css`
    :host { display: block; }
    .field { margin-bottom: 10px; }
    .field label { display: block; font-size: 10px; font-weight: 600;
      text-transform: uppercase; color: var(--muted); margin-bottom: 2px; }
    .field input, .field select, .field textarea {
      width: 100%; padding: 6px; font-size: 11px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 4px; color: var(--text); font-family: inherit;
      box-sizing: border-box; }
    .field input[type="checkbox"] { width: auto; }
    .required::after { content: ' *'; color: var(--red, #f85149); }
  `;

  private getActiveFields(): FieldDescriptor[] {
    if (!this.schema.oneOf && this.schema.properties) {
      return renderSchemaFields(this.schema, this.config);
    }

    if (!this.schema.oneOf || !this.discriminatorKey) {
      return renderSchemaFields(this.schema, this.config);
    }

    const discValue = this.config[this.discriminatorKey] as string;
    const discProp = this.schema.properties?.[this.discriminatorKey];
    const discField: FieldDescriptor = {
      key: this.discriminatorKey,
      type: 'string',
      title: discProp?.title ?? this.discriminatorKey,
      required: true,
      value: discValue,
      enumValues: discProp?.enum,
      defaultValue: undefined,
      itemType: undefined,
    };

    if (!discValue) return [discField];

    const variant = selectOneOfVariant(this.schema, this.discriminatorKey, discValue);
    if (!variant) return [discField];

    const variantFields = renderSchemaFields(variant, this.config);
    return [discField, ...variantFields];
  }

  private emitChange(key: string, value: unknown) {
    const newConfig = { ...this.config, [key]: value };
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: newConfig, bubbles: true, composed: true,
    }));
  }

  private renderField(field: FieldDescriptor) {
    if (field.enumValues) {
      return html`
        <div class="field">
          <label class="${field.required ? 'required' : ''}">${field.title}</label>
          <select @change=${(e: Event) => this.emitChange(field.key, (e.target as HTMLSelectElement).value)}>
            ${field.enumValues.map(v =>
              html`<option value=${v} ?selected=${field.value === v}>${v}</option>`
            )}
          </select>
        </div>
      `;
    }

    if (field.type === 'boolean') {
      const checked = field.value ?? field.defaultValue ?? false;
      return html`
        <div class="field">
          <label>
            <input type="checkbox" ?checked=${checked}
              @change=${(e: Event) => this.emitChange(field.key, (e.target as HTMLInputElement).checked)}>
            ${field.title}
          </label>
        </div>
      `;
    }

    if (field.type === 'integer') {
      const val = field.value ?? field.defaultValue ?? '';
      return html`
        <div class="field">
          <label class="${field.required ? 'required' : ''}">${field.title}</label>
          <input type="number" .value=${String(val)}
            @input=${(e: InputEvent) => this.emitChange(field.key, parseInt((e.target as HTMLInputElement).value, 10) || 0)}>
        </div>
      `;
    }

    if (field.type === 'array' && field.itemType === 'string') {
      const arr = (field.value as string[]) ?? [];
      return html`
        <div class="field">
          <label class="${field.required ? 'required' : ''}">${field.title}</label>
          <input type="text" .value=${arr.join(', ')} placeholder="comma-separated"
            @input=${(e: InputEvent) => {
              const val = (e.target as HTMLInputElement).value;
              this.emitChange(field.key, val ? val.split(',').map(s => s.trim()).filter(Boolean) : []);
            }}>
        </div>
      `;
    }

    const val = (field.value ?? field.defaultValue ?? '') as string;
    return html`
      <div class="field">
        <label class="${field.required ? 'required' : ''}">${field.title}</label>
        <input type="text" .value=${val}
          @input=${(e: InputEvent) => this.emitChange(field.key, (e.target as HTMLInputElement).value)}>
      </div>
    `;
  }

  override render() {
    const fields = this.getActiveFields();
    if (fields.length === 0) return nothing;
    return html`${fields.map(f => this.renderField(f))}`;
  }
}
