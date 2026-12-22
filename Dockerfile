# 构建机只有 JDK 8，工程要求 17。依赖下载和打包放在镜像内完成。
FROM eclipse-temurin:17.0.12_7-jdk AS boot-build

WORKDIR /src
COPY . .
RUN sed -i 's#services.gradle.org/distributions#mirrors.huaweicloud.com/gradle#' gradle/wrapper/gradle-wrapper.properties \
    && chmod +x gradlew \
    && ./gradlew :jinbooks-web:bootJar --no-daemon -x test

FROM eclipse-temurin:17.0.12_7-jdk-alpine

LABEL authors="JinBooks <support@jinbooks.com>"

RUN mkdir -p /jinbooks

WORKDIR /jinbooks

COPY --from=boot-build /src/jinbooks-web/build/libs/jinbooks-boot-*-ga.jar jinbooks-boot.jar

EXPOSE 9526

ENV TZ=Asia/Shanghai JAVA_OPTS="-Xms1024m -Xmx4096m -Djava.security.egd=file:/dev/./urandom"

CMD sleep 60; java -jar jinbooks-boot.jar $JAVA_OPTS
