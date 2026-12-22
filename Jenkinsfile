// ai-gateway-api 构建与发布流水线（Python 服务，Docker 镜像 + k8s 发布）。
// 对齐 sales-crm-ai：分支/标签规则、阿里云镜像仓、下游 redeploy-pipeline。
// 差异：本仓无前端构建阶段（管理台在独立仓 ai-gateway-ui）。
//
// 分支 / 标签规则：
//   develop          -> 构建并推送 snapshot 镜像，自动发布到测试环境
//   pro              -> 只构建，不推送、不发布
//   v*-pro（标签）    -> 推送版本号与 sha-<提交>，直接发布到正式环境
//   其他分支 / 标签   -> 只构建，不推送、不发布
//
// Jenkins 侧要求：
//   1. agent 标签 'linux' 的节点已安装 Docker；
//   2. 凭据：Username with password，ID = GFSAliyunImageRegistry；
//   3. 镜像：registry.cn-hangzhou.aliyuncs.com/<命名空间>/<仓库名>:<tag>；
//   4. 下游 job ../redeploy-pipeline 已存在；
//   5. Prepare Wheels / Test 两 stage 在 python 容器内执行：lunz-* 依赖全部经云效制品库
//      解析（pyproject [[tool.uv.index]] lunz-snapshot），凭证用 Jenkins 凭据 LUNZ_PYPI 注入
//      UV_INDEX_LUNZ_SNAPSHOT_USERNAME/PASSWORD，不落盘、不进镜像；
//      pytest 含 tests/test_db_comments.py 数据库对象备注强制规则；
//   6. k8s 清单与 Secret 由运维维护。
pipeline {
    agent { label 'linux' }

    options {
        buildDiscarder(logRotator(artifactDaysToKeepStr: '',
        artifactNumToKeepStr: '', daysToKeepStr: '30', numToKeepStr: '200'))
        timestamps()
        disableConcurrentBuilds()
    }

    environment {
        ALI_REGISTRY = 'registry.cn-hangzhou.aliyuncs.com'
        ALI_REGISTRY_CREDENTIAL_ID = 'AIGWAliyunImageRegistry'
        NAMESPACE = 'lunz-bod'
        DOCKERFILE = 'Dockerfile'
        PYTHON_IMAGE = 'swr.cn-east-3.myhuaweicloud.com/lunz-devops/python:3.13.18-slim'
        PIP_INDEX_URL = 'https://mirrors.aliyun.com/pypi/simple'
        PIP_DEFAULT_TIMEOUT = '120'
        PIP_RETRIES = '10'
        DEVELOP_BRANCH = 'develop'
        PRO_BRANCH = 'pro'
        TAG_PREFIX = 'v'
        TAG_SUFFIX = '-pro'
        TEST_K8S_NAMESPACE = 'aigateway-srv-dev'
        PROD_K8S_NAMESPACE = 'aigateway-srv-pro'
        REDEPLOY_JOB = '../redeploy-pipeline'
        EMAIL = 'wangcunwei@zhongruigroup.com'
    }

    stages {
        stage('Judge') {
            steps {
                script {
                    def ref = env.TAG_NAME ?: env.BRANCH_NAME
                    def job_name = env.JOB_NAME =~ /.*\/(.*)\/.*/
                    env.JOB_NAMES = job_name ? job_name[0][1] : env.JOB_NAME
                    echo "JOB_NAMES is ${env.JOB_NAMES}"

                    env.PUSH_IMAGE = 'false'
                    env.DEPLOY_ENV = ''
                    env.K8S_NAMESPACE = ''
                    def imageTag = ''
                    if (env.TAG_NAME && ref.startsWith("${TAG_PREFIX}") && ref.endsWith("${TAG_SUFFIX}")) {
                        imageTag = ref.replaceFirst("^${TAG_PREFIX}", '')
                        echo "Tag New Version ${imageTag}：正式发布"
                        env.PUSH_IMAGE = 'true'
                        env.DEPLOY_ENV = 'prod'
                        env.K8S_NAMESPACE = env.PROD_K8S_NAMESPACE
                    } else if (!env.TAG_NAME && ref == "${DEVELOP_BRANCH}") {
                        imageTag = 'snapshot'
                        echo "develop：测试环境自动发布"
                        env.PUSH_IMAGE = 'true'
                        env.DEPLOY_ENV = 'test'
                        env.K8S_NAMESPACE = env.TEST_K8S_NAMESPACE
                    } else if (!env.TAG_NAME && ref == "${PRO_BRANCH}") {
                        imageTag = 'pro'
                        echo "pro：只构建，不推送、不发布（正式请打 v*-pro 标签）"
                    } else {
                        imageTag = ref.replaceAll('[^A-Za-z0-9_.-]', '-')
                        echo "${ref} no need to push"
                    }

                    env.IMAGE_TAG = imageTag
                    env.IMAGE_REPO = "${ALI_REGISTRY}/${NAMESPACE}/${env.JOB_NAMES}"
                    env.IMAGE_URL = "${env.IMAGE_REPO}:${imageTag}"
                    echo "镜像：${env.IMAGE_URL}（推送=${env.PUSH_IMAGE} 发布环境=${env.DEPLOY_ENV ?: '无'}）"
                }
            }
        }

        stage('Prepare Wheels') {
            steps {
                script {
                    // lunz-* wheel 按 uv.lock 钉版从云效制品库下载（凭据不进镜像构建，避免 docker history 泄漏）。
                    // 需在 Jenkins 凭据中添加 Username with password，ID = LUNZ_PYPI（云效 PyPI 仓账号）。
                    withCredentials([usernamePassword(credentialsId: 'LUNZ_PYPI',
                                                      usernameVariable: 'LUNZ_PYPI_USERNAME',
                                                      passwordVariable: 'LUNZ_PYPI_PASSWORD')]) {
                        docker.image("${PYTHON_IMAGE}").inside('-v /tmp/pip-cache:/root/.cache -e LUNZ_PYPI_USERNAME -e LUNZ_PYPI_PASSWORD') {
                            sh 'pip install --no-cache-dir uv -i ${PIP_INDEX_URL} && python scripts/build_dist.py'
                        }
                    }
                }
            }
        }

        stage('Test') {
            steps {
                script {
                    // pytest 全量：真实 PG 由 pgserver 嵌入式提供，无需外部服务；
                    // 数据库对象备注强制规则（test_db_comments.py）在此拦截漏注释的迁移。
                    // lunz-* 经云效制品库解析，凭证经 UV_INDEX_LUNZ_SNAPSHOT_* 注入。
                    withCredentials([usernamePassword(credentialsId: 'LUNZ_PYPI',
                                                      usernameVariable: 'UV_INDEX_LUNZ_SNAPSHOT_USERNAME',
                                                      passwordVariable: 'UV_INDEX_LUNZ_SNAPSHOT_PASSWORD')]) {
                        docker.image("${PYTHON_IMAGE}").inside('-v /tmp/pip-cache:/root/.cache -e UV_INDEX_LUNZ_SNAPSHOT_USERNAME -e UV_INDEX_LUNZ_SNAPSHOT_PASSWORD') {
                            sh 'pip install --no-cache-dir uv -i ${PIP_INDEX_URL} && uv sync --frozen && uv run python -m pytest tests/ -q'
                        }
                    }
                }
            }
        }

        stage('Build Details') {
            stages {
                stage('Push') {
                    steps {
                        script {
                            env.COMMIT_SHA = sh(returnStdout: true, script: 'git rev-parse --short=8 HEAD').trim()
                            def buildArgs = """\
                                --build-arg PYTHON_IMAGE=${PYTHON_IMAGE} \
                                --build-arg PIP_INDEX_URL=${PIP_INDEX_URL} \
                                --build-arg PIP_DEFAULT_TIMEOUT=${PIP_DEFAULT_TIMEOUT} \
                                --build-arg PIP_RETRIES=${PIP_RETRIES} \
                                -f ${DOCKERFILE} .\
                            """.stripIndent().trim()
                            def image = docker.build("${env.IMAGE_URL}", buildArgs)
                            if (env.PUSH_IMAGE == 'true') {
                                docker.withRegistry("https://${ALI_REGISTRY}", "${ALI_REGISTRY_CREDENTIAL_ID}") {
                                    image.push()
                                    echo "已推送: ${env.IMAGE_TAG}"
                                    image.push("sha-${env.COMMIT_SHA}")
                                    echo "已推送: sha-${env.COMMIT_SHA}"
                                }
                            }
                        }
                    }
                }

                stage('Deploy') {
                    when {
                        expression {
                            return env.DEPLOY_ENV != ''
                        }
                    }
                    steps {
                        script {
                            build job: "${REDEPLOY_JOB}", parameters: [
                                string(name: 'service_name', value: "${env.JOB_NAMES}"),
                                string(name: 'deploy_env', value: "${env.DEPLOY_ENV}"),
                                string(name: 'k8s_namespace', value: "${env.K8S_NAMESPACE}"),
                                string(name: 'image_url', value: "${env.IMAGE_URL}"),
                            ], wait: false
                        }
                    }
                }
            }
        }
    }

    post {
        always {
            mail subject: """构建通知:${env.JOB_NAME} - Build # ${env.BUILD_NUMBER} - ${currentBuild.result?:'SUCCESS'}""",
            body: """
            <hr/>
            <font color="red">(本邮件是程序自动下发的，请勿回复！)</font><br/><hr/>
            项目名称：${env.JOB_NAME}<br/><hr/>
            构建编号：${env.BUILD_NUMBER}<br/><hr/>
            构建结果：${currentBuild.result}  <br/><hr/>
            构建时长：${currentBuild.duration}ms <br/><hr/>
            构建日志地址：<a href="${env.BUILD_URL}console">${env.BUILD_URL}console</a><br/><hr/>
            构建地址：<a href="${env.BUILD_URL}">${env.BUILD_URL}</a><br/><hr/>
            """,
            charset: 'utf-8',
            mimeType: 'text/html',
            to: "${EMAIL}"
        }
    }
}
