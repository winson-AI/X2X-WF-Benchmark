# Java 迁移边界

逐一标记 boxed null、平台类型、重载选择、泛型擦除与受检异常。区分 equals 和身份比较，冻结 long、BigDecimal 的精度与序列化字段名。线程池与 Handler 迁移要核对线程亲和性、回调次序、移除监听和取消后写入。
