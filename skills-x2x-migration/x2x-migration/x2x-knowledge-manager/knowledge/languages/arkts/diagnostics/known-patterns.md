# 常见编译错误

以下为 2026-03-27 的诊断快照。出现次数仅反映当时的样本。

---

## 诊断索引

| # | 错误码或类型 | 次数 | 简述 |
|---|-------------------|-----------|-------------------|
| 1 | arkts-identifiers-as-prop-names | 85 | ValuesBucket 计算属性名 |
| 2 | type mismatch (EventData) | 16 | EventData 两次类型转换 |
| 3 | arkts-no-untyped-obj-literals | 9 | 缺少类型的对象字面量 |
| 4 | type mismatch (promptAction) | 8 | promptAction 按钮颜色类型 |
| 5 | type error (@Prop) | 3 | @Prop 命名冲突 |

---

## 1. ValuesBucket 计算属性名

- **日期**: 2026-03-27
- **错误信息**: `arkts-identifiers-as-prop-names`
- **次数**: 85 次

**错误信息**:
```typescript
const bucket: ValuesBucket = {
  [ColumnName.TITLE]: title,   // ERROR: computed property name not allowed
  [ColumnName.URL]: url,
};
```

**修正示例**:
```typescript
const bucket: ValuesBucket = {};
bucket[ColumnName.TITLE] = title;
bucket[ColumnName.URL] = url;
```

**Rule**: ArkTS forbids computed property names (`[expr]: value`) in object literals. Build the object first, then assign properties via bracket notation.

---

## 2. EventData 两次类型转换

- **日期**: 2026-03-27
- **错误信息**: type mismatch
- **次数**: 16 次

**错误信息**:
```typescript
emitter.on({ eventId: 1 }, (data: emitter.EventData) => {
  const value = data.data?.['key'] as string;  // ERROR: data.data is optional Record, direct cast fails
});
```

**修正示例**:
```typescript
emitter.on({ eventId: 1 }, (data: emitter.EventData) => {
  const raw = data.data as Record<string, Object>;
  const value = raw['key'] as string;
});
```

**Rule**: `EventData.data` is typed `Record<string, Object> | undefined`. Access requires two steps: (1) cast to `Record<string, Object>`, (2) cast the extracted value to the target type.

---

## 3. 缺少类型的对象字面量

- **日期**: 2026-03-27
- **错误信息**: `arkts-no-untyped-obj-literals`
- **次数**: 9 次

**错误信息**:
```typescript
const options = {
  title: 'Hello',
  message: 'World',
};  // ERROR: object literal without explicit type annotation
```

**修正示例**:
```typescript
interface DialogOptions {
  title: string;
  message: string;
}
const options: DialogOptions = {
  title: 'Hello',
  message: 'World',
};
```

**Rule**: ArkTS requires all object literals to have an explicit type. Define an `interface` or `class` and annotate the variable.

---

## 4. promptAction 按钮颜色类型

- **日期**: 2026-03-27
- **错误信息**: type mismatch
- **次数**: 8 次

**错误信息**:
```typescript
promptAction.showDialog({
  buttons: [
    { text: 'OK', color: '#ff0000' }   // ERROR: color expects ResourceColor, not string
  ]
});
```

**修正示例**:
```typescript
promptAction.showDialog({
  buttons: [
    { text: 'OK', color: Color.Red }
  ]
});
// Or use $r('app.color.xxx') for resource reference
```

**Rule**: `promptAction.showDialog` button `color` property expects `ResourceColor` type (Color enum or `$r()` resource reference), not a raw hex string.

---

## 5. @Prop 命名冲突

- **日期**: 2026-03-27
- **错误信息**: type error
- **次数**: 3 次

**错误信息**:
```typescript
@Component
struct MyComponent {
  @Prop title: string = '';   // ERROR: 'title' conflicts with built-in component property
}
```

**修正示例**:
```typescript
@Component
struct MyComponent {
  @Prop itemTitle: string = '';   // Renamed to avoid conflict
}
```

**Rule**: Certain property names (`title`, `content`, `action`, etc.) conflict with built-in component attributes. Prefix with a domain-specific qualifier (e.g., `itemTitle`, `feedTitle`).
