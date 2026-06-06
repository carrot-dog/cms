<?php

class upload_local_ctl
{
    // 框架初始化
    public function _init()
    {

    }

    public function index()
    {
        header('Content-Type: application/json');

        try {

            // =====================================================
            // 参数
            // =====================================================

            $album = isset($_POST['album'])
                ? trim($_POST['album'])
                : '';

            $tags = isset($_POST['tags'])
                ? trim($_POST['tags'])
                : '';

            // =====================================================
            // 检查
            // =====================================================

            if (!$album) {

                echo json_encode([
                    'code' => 0,
                    'msg' => 'album empty'
                ]);

                exit;
            }

            if (empty($_FILES['file'])) {

                echo json_encode([
                    'code' => 0,
                    'msg' => 'no file'
                ]);

                exit;
            }

            // =====================================================
            // 项目根目录
            // =====================================================

            $root = dirname(dirname(dirname(__FILE__)));

            // =====================================================
            // uploads
            // =====================================================

            $upload_root = $root . '/uploads/';

            if (!is_dir($upload_root)) {

                mkdir($upload_root, 0777, true);
            }

            // =====================================================
            // 相册目录
            // =====================================================

            $album_dir_name = preg_replace(
                '/[\\\\\\/\\:\\*\\?\\"\\<\\>\\|]/',
                '_',
                $album
            );

            $album_dir = $upload_root . $album_dir_name . '/';

            if (!is_dir($album_dir)) {

                mkdir($album_dir, 0777, true);
            }

            // =====================================================
            // 原始文件名
            // =====================================================

            $filename = $_FILES['file']['name'];

            // UTF8安全
            $filename = iconv(
                'UTF-8',
                'UTF-8//IGNORE',
                $filename
            );

            // 去危险字符
            $filename = preg_replace(
                '/[^\w\-\.\x{4e00}-\x{9fa5}]/u',
                '_',
                $filename
            );

            if (!$filename) {

                $filename = time() . '.jpg';
            }

            // =====================================================
            // 文件路径
            // =====================================================

            $filepath = $album_dir . $filename;

            // =====================================================
            // 防止重名
            // =====================================================

            if (file_exists($filepath)) {

                $info = pathinfo($filename);

                $name = $info['filename'];

                $ext = isset($info['extension'])
                    ? '.' . $info['extension']
                    : '';

                $filename = $name . '_' . time() . $ext;

                $filepath = $album_dir . $filename;
            }

            // =====================================================
            // 上传
            // =====================================================

            if (!move_uploaded_file(
                $_FILES['file']['tmp_name'],
                $filepath
            )) {

                echo json_encode([
                    'code' => 0,
                    'msg' => 'move fail'
                ]);

                exit;
            }

            // =====================================================
            // tags
            // =====================================================

            $tag_file = $album_dir . 'tags.txt';

            if ($tags) {

                file_put_contents(
                    $tag_file,
                    $tags
                );
            }

            // =====================================================
            // 返回URL
            // =====================================================

            $url = '/uploads/'
                . rawurlencode($album_dir_name)
                . '/'
                . rawurlencode($filename);

            echo json_encode([
                'code' => 1,
                'album' => $album,
                'tags' => $tags,
                'filename' => $filename,
                'url' => $url
            ]);

        } catch (Exception $e) {

            echo json_encode([
                'code' => 0,
                'msg' => $e->getMessage()
            ]);
        }

        exit;
    }
}