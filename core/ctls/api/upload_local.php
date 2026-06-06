<?php

class upload_local_ctl
{
    public function index()
    {
        header('Content-Type: application/json');

        if (empty($_FILES['file'])) {

            echo json_encode([
                'code' => 0,
                'msg' => 'no file'
            ]);

            return;
        }

        $dir = ROOTDIR . 'uploads/';

        if (!is_dir($dir)) {

            mkdir($dir, 0777, true);
        }

        $ext = pathinfo(
            $_FILES['file']['name'],
            PATHINFO_EXTENSION
        );

        $filename = md5(
            time() . rand(1000,9999)
        ) . '.' . $ext;

        $filepath = $dir . $filename;

        if (!move_uploaded_file(
            $_FILES['file']['tmp_name'],
            $filepath
        )) {

            echo json_encode([
                'code' => 0,
                'msg' => 'move fail'
            ]);

            return;
        }

        echo json_encode([
            'code' => 1,
            'url' => '/uploads/' . $filename
        ]);
    }
}