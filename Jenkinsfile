pipeline {
    agent { label 'linux' }

    // keep 30 days, 200 builds.
    options {
        buildDiscarder(logRotator(artifactDaysToKeepStr: '',
        artifactNumToKeepStr: '', daysToKeepStr: '30', numToKeepStr: '200'))
        timestamps()
    }

    // global environment
    environment {
        NAMESPACE = 'lunz-bod'
        DEFAULT_IMAGE_TAG = '1.0.0-snapshot'
        DEVELOP_TEST_IMAGE_TAG = '0.1.5-test'
        ALI_REGISTRY = 'registry.cn-hangzhou.aliyuncs.com'
        ALI_REGISTRY_CREDENTIAL_ID = 'GFSAliyunImageRegistry'
        DOCKERFILE = 'Dockerfile'
        PYTHON_IMAGE = 'swr.cn-east-3.myhuaweicloud.com/lunz-devops/python:3.13.18-slim'
        PIP_INDEX_URL = 'https://mirrors.aliyun.com/pypi/simple'
        DEVELOP_PREFIX = 'develop'
        BRANCH_PREFIX = 'master/'
        TAG_PREFIX = 'v'
        DETAILS_BUILDING = true
        DEPLOY_BUILDING = true
        EMAIL = 'wangcunwei@zhongruigroup.com'
    }


    stages {
        stage ('Judge'){
            steps{
                script{
                    def matcher = env.BRANCH_NAME =~ /.*/
                    def branch_name = matcher[0]
                    def job_name = env.JOB_NAME =~ /.*\/(.*)\/.*/
                    env.JOB_NAMES = job_name[0][1]
                    if (branch_name.startsWith("${DEVELOP_PREFIX}")) {
                        def IMAGE_TAG = branch_name.replaceAll("${DEVELOP_PREFIX}","")
                        IMAGE_TAG = IMAGE_TAG + '1.0.0-snapshot'
                        env.IMAGE_URL = "${ALI_REGISTRY}/${NAMESPACE}/${env.JOB_NAMES}:${IMAGE_TAG}"
                        echo "${env.IMAGE_URL}"
                        DEPLOY_BUILDING = true
                    }else if (branch_name.startsWith("${BRANCH_PREFIX}")) {
                        def IMAGE_TAG = branch_name.replaceAll("${BRANCH_PREFIX}","")
                        IMAGE_TAG = IMAGE_TAG + '-alpha'
                        echo "Release New Version ${IMAGE_TAG}"
                        env.IMAGE_URL = "${ALI_REGISTRY}/${NAMESPACE}/${env.JOB_NAMES}:${IMAGE_TAG}"
                        echo "${env.IMAGE_URL}"
                        DEPLOY_BUILDING = true
                    }else if (branch_name.startsWith("${TAG_PREFIX}")) {
                        def IMAGE_TAG = branch_name.replaceAll("${TAG_PREFIX}","")
                        echo "Tag New Version ${IMAGE_TAG}"
                        env.IMAGE_URL = "${ALI_REGISTRY}/${NAMESPACE}/${env.JOB_NAMES}:${IMAGE_TAG}"
                        echo "${env.IMAGE_URL}"
                        DEPLOY_BUILDING = true
                    }else if (branch_name.length() >= 1){
                        echo "${branch_name} no need to build"
                        DETAILS_BUILDING = false
                    }
                }
            }
        }

        stage('Prepare Wheels') {

            when {
                expression {
                    DETAILS_BUILDING
                }
            }

            steps {
                script {
                    // lunz-* wheel 按 uv.lock 钉版从云效制品库下载。
                    // 注意：凭据按需求直接内联在此（会进 Git 历史，后续应迁回 Jenkins 凭据 LUNZ_PYPI）。
                    withEnv(['LUNZ_PYPI_USERNAME=6707359fd229156c3ea805dc',
                             'LUNZ_PYPI_PASSWORD=MHyhS-jC_1_6']) {
                        docker.image("${PYTHON_IMAGE}").inside('-v /tmp/pip-cache:/root/.cache -e LUNZ_PYPI_USERNAME -e LUNZ_PYPI_PASSWORD') {
                            // Jenkins 以 -u 1201:1201 起容器，HOME 不可写：pip 装 uv 时会回退到
                            // 用户安装并落到 /.local 报 Permission denied。把 HOME 指到可写的 /tmp，
                            // pip 的 --user 安装与 uv 自身的缓存才有地方落地。
                            sh '''
                                export HOME=/tmp
                                export PATH="$HOME/.local/bin:$PATH"
                                export UV_DEFAULT_INDEX="$PIP_INDEX_URL"
                                # build_dist.py 里的 uv export 要解析 pyproject 的 lunz-snapshot 索引，
                                # 凭据与上面 wheel 下载用的是同一套云效账号/令牌。
                                export UV_INDEX_LUNZ_SNAPSHOT_USERNAME="$LUNZ_PYPI_USERNAME"
                                export UV_INDEX_LUNZ_SNAPSHOT_PASSWORD="$LUNZ_PYPI_PASSWORD"
                                pip install --no-cache-dir --user uv -i "$PIP_INDEX_URL"
                                uv --version
                                python scripts/build_dist.py
                            '''
                        }
                    }
                }
            }
        }

        stage('Build Details'){

            when {
                expression {
                    DETAILS_BUILDING
                }
            }

            stages{
                stage ('Push'){
                    steps{
                        script{
                            // 依赖层与业务代码分层。优先用 BuildKit：requirements.lock 与 lunz wheel
                            // 不变时复用已有层，pip 下载再挂本地缓存。构建机未开 BuildKit 时退回
                            // --cache-from 上一版镜像，至少业务代码变更不会重装依赖。
                            sh """
                                export DOCKER_BUILDKIT=1
                                if docker build --build-arg BUILDKIT_INLINE_CACHE=1 -f ${env.DOCKERFILE} -t ${env.IMAGE_URL} .; then
                                    exit 0
                                fi
                                echo "BuildKit 不可用，去掉 cache mount 后用上一版镜像做层缓存"
                                docker pull ${env.IMAGE_URL} || true
                                sed '/^# syntax=/d; /--mount=type=cache/d' ${env.DOCKERFILE} > Dockerfile.legacy
                                docker build --cache-from ${env.IMAGE_URL} -f Dockerfile.legacy -t ${env.IMAGE_URL} .
                            """
                            docker.withRegistry("https://${env.ALI_REGISTRY}", "${ALI_REGISTRY_CREDENTIAL_ID}") {
                                docker.image(env.IMAGE_URL).push()
                                if (env.BRANCH_NAME == env.DEVELOP_PREFIX) {
                                    // 测试环境继续使用固定镜像标签，和 snapshot 发布同一份镜像。
                                    def testImage = "${env.ALI_REGISTRY}/${env.NAMESPACE}/${env.JOB_NAMES}:${env.DEVELOP_TEST_IMAGE_TAG}"
                                    sh "docker tag ${env.IMAGE_URL} ${testImage}"
                                    sh "docker push ${testImage}"
                                }
                            }
                        }
                    }
                }

                stage('Deploy') {

                    when {
                        expression {
                            DEPLOY_BUILDING
                        }
                    }

                    steps {
                        script{
                            build job: '../redeploy-pipeline', parameters:[
                            string(name: 'service_name', value: "${env.JOB_NAMES}"),
                            ], wait:false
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
