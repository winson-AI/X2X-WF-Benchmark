# ArkUI 组件构建规则

## Part A: build() 方法体限制（最高频）

build() 内只允许 **UI 描述语句**（组件声明 + 链式属性/事件 + 条件/循环渲染）。以下均**禁止**：

### A1. 禁止声明局部变量

```ts
// ❌ build() 内声明变量
build() {
  const isVip = this.user.isVip
  Column() {
    Text(isVip ? 'VIP' : 'Normal')
  }
}

// ✅ 提升到类属性或 aboutToAppear 预计算
@State isVip: boolean = false

aboutToAppear() {
  this.isVip = this.user.isVip
}

build() {
  Column() {
    Text(this.isVip ? 'VIP' : 'Normal')
  }
}

// ✅ 简单表达式可直接内联
build() {
  Column() {
    Text(this.user.isVip ? 'VIP' : 'Normal')
  }
}
```

### A2. 禁止 console.log / console 调用

```ts
// ❌
build() {
  console.log('rendering')
  Column() { ... }
}

// ✅ 移到生命周期或事件回调
aboutToAppear() {
  console.log('rendering')
}
```

### A3. 禁止 switch 语句

```ts
// ❌
build() {
  Column() {
    switch (this.type) {
      case 'A': Text('A'); break
      case 'B': Text('B'); break
    }
  }
}

// ✅ 用 if/else
build() {
  Column() {
    if (this.type === 'A') {
      Text('A')
    } else if (this.type === 'B') {
      Text('B')
    }
  }
}
```

### A4. 禁止 for/while 循环

```ts
// ❌
build() {
  Column() {
    for (let i = 0; i < this.list.length; i++) {
      Text(this.list[i])
    }
  }
}

// ✅ 用 ForEach
build() {
  Column() {
    ForEach(this.list, (item: string) => {
      Text(item)
    }, (item: string) => item)
  }
}
```

### A5. 禁止调用普通函数（非 @Builder）

```ts
// ❌
build() {
  Column() {
    this.renderHeader() // 普通方法
  }
}

// ✅ 用 @Builder
@Builder
renderHeader() {
  Text('Header')
}

build() {
  Column() {
    this.renderHeader()
  }
}
```

### A6. 禁止在 UI 描述中赋值状态变量

```ts
// ❌
build() {
  this.count = 0
  Column() { ... }
}

// ✅ 放到事件回调
build() {
  Column() {
    Button('Reset')
      .onClick(() => {
        this.count = 0
      })
  }
}
```

### A7. 禁止 return / async / await

```ts
// ❌
build() {
  if (!this.visible) return  // 禁止 return
  const data = await fetchData()  // 禁止 async/await
  Column() { ... }
}

// ✅
build() {
  Column() {
    if (this.visible) {
      // UI 内容
    }
  }
}
```

### A8. 禁止本地作用域块 `{}`

```ts
// ❌
build() {
  Column() {
    {
      Text('hello')
    }
  }
}

// ✅ 直接写组件
build() {
  Column() {
    Text('hello')
  }
}
```

---

## Part B: build() 结构要求

### B1. 只能有一个根组件

```ts
// ❌ 多个根
build() {
  Column() { ... }
  Row() { ... }
}

// ✅ 一个根
build() {
  Column() {
    Row() { ... }
  }
}
```

### B2. @Entry 组件的根必须是容器组件

```ts
// ❌
@Entry
@Component
struct MyPage {
  build() {
    Text('hello')  // Text 是原子组件，不能做 @Entry 的根
  }
}

// ✅
@Entry
@Component
struct MyPage {
  build() {
    Column() {
      Text('hello')
    }
  }
}
```

### B3. ForEach/LazyForEach 不能作为根组件

```ts
// ❌
build() {
  ForEach(this.list, (item: string) => {
    Text(item)
  })
}

// ✅
build() {
  List() {
    ForEach(this.list, (item: string) => {
      ListItem() {
        Text(item)
      }
    })
  }
}
```

---

## Part C: 组件子节点约束

### C1. 原子组件无子节点

`Text`、`Image`、`Blank`、`TextInput`、`TextArea`、`Divider`、`Progress`、`Toggle`、`Rating`、`Slider` 等原子组件不接受子组件。

```ts
// ❌
Text('hello') {
  Image($r('app.media.icon'))
}

// ✅
Column() {
  Text('hello')
  Image($r('app.media.icon'))
}
```

### C2. 单子组件限制

`Button`、`Badge`、`MenuItem` 等只允许一个子组件。

```ts
// ❌
Button() {
  Text('OK')
  Image($r('app.media.icon'))
}

// ✅
Button() {
  Row() {
    Image($r('app.media.icon'))
    Text('OK')
  }
}
```

### C3. 特定子组件类型

```ts
// Tabs 只接受 TabContent 子组件
Tabs() {
  TabContent() { ... }.tabBar('Tab1')
  TabContent() { ... }.tabBar('Tab2')
}

// List 只接受 ListItem / ListItemGroup
List() {
  ListItem() { ... }
  ListItemGroup() { ... }
}

// Grid 只接受 GridItem
Grid() {
  GridItem() { ... }
}

// Swiper 直接接受子组件
Swiper() {
  Text('Page1')
  Text('Page2')
}
```

---

状态相关规则见[装饰器](component-decorator.md)，列表和条件渲染见[渲染实践](rendering-practice.md)。
