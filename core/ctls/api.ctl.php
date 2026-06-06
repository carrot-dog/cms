<?php
error_reporting(0);
ini_set('display_errors', 0);
ini_set('display_startup_errors', 0);
class api_ctl
{
    private $mdl_album;
    private $mdl_photo;

    function _init()
    {
        $this->mdl_album = & loader::model('album');
        $this->mdl_photo = & loader::model('photo');
    }

    public function spider_import()
    {
        header('Content-Type:application/json;charset=utf-8');

        $is_upload = !empty($_FILES['images']);

        if($is_upload)
        {
            $album_name = trim($_POST['album']);
            $desc = trim($_POST['desc']);
            $tags = trim($_POST['tags']);
            // ✅ 接收分类ID
            $cate_id = isset($_POST['cate_id']) ? intval($_POST['cate_id']) : 0;
            // ✅ 接收自定义相册ID
            $custom_aid = isset($_POST['aid']) ? intval($_POST['aid']) : 0;
        }
        else
        {
            $raw = file_get_contents('php://input');
            $json = json_decode($raw,true);

            if(!$json)
            {
                exit(json_encode(array('code'=>0, 'msg'=>'json error')));
            }

            $album_name = trim($json['album']);
            $desc = trim($json['desc']);
            $tags = trim($json['tags']);
            $images = $json['images'];
            // ✅ 接收分类ID
            $cate_id = isset($json['cate_id']) ? intval($json['cate_id']) : 0;
            // ✅ 接收自定义相册ID
            $custom_aid = isset($json['aid']) ? intval($json['aid']) : 0;
        }

        if(!$album_name)
        {
            exit(json_encode(array('code'=>0, 'msg'=>'album empty')));
        }

        // 创建相册（支持自定义AID）
        if($custom_aid > 0)
        {
            // 检查该aid是否已存在（包括已删除的）
            $check = $this->mdl_album->get_info($custom_aid);
            if($check)
            {
                if($check['deleted'] == 0)
                {
                    // 相册已存在且未删除，直接使用该ID
                    $album_id = $custom_aid;
                }
                else
                {
                    // 相册已删除，恢复并更新信息
                    $this->mdl_album->update($custom_aid, array(
                        'name' => $album_name,
                        'desc' => $desc,
                        'tags' => $tags,
                        'deleted' => 0,
                        'up_time' => time(),
                        'cate_id' => $cate_id
                    ));
                    $album_id = $custom_aid;
                }
            }
            else
            {
                // 相册不存在，使用自定义AID直接插入
                $album_data = array(
                    'id' => $custom_aid,
                    'name' => $album_name,
                    'desc' => $desc,
                    'tags' => $tags,
                    'create_time' => time(),
                    'up_time' => time(),
                    'enable_comment' => 1,
                    'cate_id' => $cate_id
                );
                
                // 直接使用SQL插入指定ID
                $this->mdl_album->db->insert('#@albums', $album_data);
                if(!$this->mdl_album->db->query())
                {
                    exit(json_encode(array(
                        'code' => 0,
                        'msg' => '创建相册失败: ' . ($this->mdl_album->db->lasterr ?? '未知错误')
                    )));
                }
                $album_id = $custom_aid;
            }
        }
        else
        {
            $album_data = array(
                'name' => $album_name,
                'desc' => $desc,
                'tags' => $tags,
                'create_time' => time(),
                'up_time' => time(),
                'enable_comment' => 1,
                'cate_id' => $cate_id
            );
            $album_id = $this->mdl_album->save($album_data);
        }
    
        if(!$album_id)
        {
            exit(json_encode(array('code'=>0, 'msg'=>'album create fail')));
        }
        if($tags)
        {
            $tag_mdl = &loader::model('tag');
            $tag_mdl->save_tags($album_id,$tags,1);
        }
        // 处理上传的文件
        if($is_upload)
        {
            $upload_count = 0;

            foreach($_FILES['images']['tmp_name'] as $k => $tmp)
            {
                if(!$tmp || $_FILES['images']['error'][$k] != 0)
                {
                    continue;
                }

                $filename = $_FILES['images']['name'][$k];
                $filename = preg_replace('/[^\w\-\.\x{4e00}-\x{9fa5}]/u', '_', $filename);

                $dir = ROOTDIR . 'uploads/' . date('Ym') . '/';

                if(!is_dir($dir))
                {
                    mkdir($dir, 0777, true);
                }

                $filepath = $dir . $filename;

                if(file_exists($filepath))
                {
                    $info = pathinfo($filename);
                    $filename = $info['filename'] . '_' . time() . '.' . ($info['extension'] ?? 'jpg');
                    $filepath = $dir . $filename;
                }

                if(move_uploaded_file($tmp, $filepath))
                {
                    if(method_exists($this->mdl_photo, 'save_upload'))
                    {
                        $this->mdl_photo->save_upload($album_id, $filepath, $filename);
                    }
                    else
                    {
                        $url = '/uploads/' . date('Ym') . '/' . $filename;
                        $photo_data = array(
                            'album_id' => $album_id,
                            'name' => $filename,
                            'path' => $url,
                            'create_time' => time()
                        );
                        $this->mdl_photo->save($photo_data);
                    }
                    
                    $upload_count++;
                }
            }

            // ✅ 更新相册分类和标签
            if($this->mdl_album)
            {
                // 更新分类ID
                if($cate_id > 0)
                {
                        $this->mdl_album->update($album_id,array('cate_id'=>$cate_id)
                        );

                       $this->mdl_photo->update_by_aid( $album_id,array('cate_id'=>$cate_id)
                       );
                }
                
                // 更新标签（如果模型支持）
                if($tags && method_exists($this->mdl_album, 'update_tags'))
                {
                    $this->mdl_album->update_tags($album_id, $tags);
                }
                
                // 更新图片数量和封面
                if(method_exists($this->mdl_album, 'update_photos_num'))
                {
                    $this->mdl_album->update_photos_num($album_id);
                }
                
                // 获取实际入库图片总数
                $actual_photos_num = 0;
                if($this->mdl_photo && $this->mdl_photo->db) {
                    $this->mdl_photo->db->select(
                        '#@photos', 
                        'COUNT(*) as total', 
                        'album_id = ' . intval($album_id) . ' AND deleted = 0'
                    );
                    $photo_result = $this->mdl_photo->db->getRow();
                    $actual_photos_num = $photo_result ? intval($photo_result['total']) : 0;
                }
                
                if(method_exists($this->mdl_album, 'check_repare_cover'))
                {
                    $this->mdl_album->check_repare_cover($album_id);
                }
            }
        }
        else
        {
            if(empty($images))
            {
                exit(json_encode(array('code'=>0, 'msg'=>'images empty')));
            }

            foreach($images as $img)
            {
                $photo_data = array(
                    'album_id' => $album_id,
                    'name' => basename($img),
                    'path' => $img,
                    'create_time' => time()
                );
                $this->mdl_photo->save($photo_data);
            }
            
            // ✅ JSON模式也更新分类
            if($cate_id > 0 && method_exists($this->mdl_photo, 'update_by_aid'))
            {
                $this->mdl_photo->update_by_aid($album_id, array('cate_id' => $cate_id));
            }
            
            // 更新相册图片数量
            if(method_exists($this->mdl_album, 'update_photos_num'))
            {
                $this->mdl_album->update_photos_num($album_id);
            }
        }
        
        // 获取实际入库图片总数（两种模式都需要）
        $actual_photos_num = 0;
        $upload_count = isset($upload_count) ? $upload_count : 0;
        if($this->mdl_photo && $this->mdl_photo->db) {
            $this->mdl_photo->db->select(
                '#@photos', 
                'COUNT(*) as total', 
                'album_id = ' . intval($album_id) . ' AND deleted = 0'
            );
            $photo_result = $this->mdl_photo->db->getRow();
            $actual_photos_num = $photo_result ? intval($photo_result['total']) : 0;
        }
        
        // 对比上传数量与实际入库数量（1=一致，0=不一致）
        $count_match = ($upload_count > 0 && $actual_photos_num == $upload_count) ? 1 : 0;

        exit(json_encode(array(
            'code' => 1,
            'msg' => 'success',
            'album_id' => $album_id,
            'cate_id' => $cate_id,
            'photos_num' => $actual_photos_num,
            'upload_count' => $upload_count,
            'count_match' => $count_match
        )));
    }
    public function fix_cover()
    {
        header('Content-Type: application/json; charset=utf-8');

        // 获取分页参数
        $page = isset($_GET['page']) ? intval($_GET['page']) : 1;
        $limit = isset($_GET['limit']) ? intval($_GET['limit']) : 10;
        $fix = isset($_GET['fix']) ? ($_GET['fix'] === 'true') : false;
        $album_id = isset($_GET['album_id']) ? intval($_GET['album_id']) : 0;

        $offset = ($page - 1) * $limit;

        try {
            // 查询所有未删除的相册
            $where = 'deleted = 0';
            if ($album_id > 0) {
                $where .= ' AND id = ' . $album_id;
            }

            // 获取总数
            $this->mdl_album->db->select('#@albums', 'COUNT(*) as total', $where);
            $total_result = $this->mdl_album->db->getRow();
            $total = $total_result ? $total_result['total'] : 0;

            // 获取当前页相册
            $this->mdl_album->db->select('#@albums', '*', $where, 'id ASC', $limit, $offset);
            $albums = $this->mdl_album->db->getAll();

            if (empty($albums)) {
                exit(json_encode(array(
                    'code' => 0,
                    'msg' => '没有更多相册了',
                    'data' => array(
                        'total' => $total,
                        'page' => $page,
                        'albums' => []
                    )
                )));
            }

            $results = array();
            $fixed_count = 0;
            $correct_count = 0;
            $empty_count = 0;
            $error_count = 0;

            foreach ($albums as $album) {
                $result = array(
                    'album_id' => $album['id'],
                    'album_name' => $album['name'],
                    'current_cover_id' => $album['cover_id'],
                    'photos_num' => $album['photos_num'],
                    'status' => '',
                    'message' => '',
                    'fixed' => false
                );

                // 如果相册没有图片
                if ($album['photos_num'] == 0) {
                    $result['status'] = 'empty';
                    $result['message'] = '相册为空，无图片';
                    $empty_count++;
                    $results[] = $result;
                    continue;
                }

                // 查询该相册的第一张图片（按id升序）
                $this->mdl_photo->db->select(
                    '#@photos', 
                    'id, name, path, thumb', 
                    'album_id = ' . intval($album['id']) . ' AND deleted = 0', 
                    'id ASC', 
                    1
                );
                $first_photo = $this->mdl_photo->db->getRow();

                if (!$first_photo) {
                    $result['status'] = 'error';
                    $result['message'] = '无法获取第一张图片';
                    $error_count++;
                    $results[] = $result;
                    continue;
                }

                $result['first_photo_id'] = $first_photo['id'];
                $result['first_photo_name'] = $first_photo['name'];

                // 检查当前封面是否为第一张图片
                if ($album['cover_id'] == $first_photo['id']) {
                    $result['status'] = 'correct';
                    $result['message'] = '封面已是第一张图片，无需修复';
                    $correct_count++;
                } else {
                    if ($fix) {
                        // 执行修复
                        try {
                            // 先清除所有图片的封面标记
                            $this->mdl_album->db->update(
                                '#@photos',
                                'album_id = ' . intval($album['id']),
                                array('is_cover' => 0)
                            );
                            $this->mdl_album->db->query();

                            // 设置第一张图片为封面
                            $this->mdl_album->db->update(
                                '#@photos',
                                'id = ' . intval($first_photo['id']),
                                array('is_cover' => 1)
                            );
                            $this->mdl_album->db->query();

                            // 更新相册的封面ID
                            $this->mdl_album->db->update(
                                '#@albums',
                                'id = ' . intval($album['id']),
                                array('cover_id' => $first_photo['id'])
                            );
                            $this->mdl_album->db->query();

                            $result['status'] = 'fixed';
                            $result['message'] = '封面已修复为第一张图片（原封面ID：' . $album['cover_id'] . '，新封面ID：' . $first_photo['id'] . '）';
                            $result['fixed'] = true;
                            $result['old_cover_id'] = $album['cover_id'];
                            $result['new_cover_id'] = $first_photo['id'];
                            $fixed_count++;
                        } catch (Exception $e) {
                            $result['status'] = 'error';
                            $result['message'] = '修复失败：' . $e->getMessage();
                            $error_count++;
                        }
                    } else {
                        $result['status'] = 'need_fix';
                        $result['message'] = '封面不是第一张图片（当前封面ID：' . $album['cover_id'] . '，应改为ID：' . $first_photo['id'] . '）';
                        $result['old_cover_id'] = $album['cover_id'];
                        $result['should_be_id'] = $first_photo['id'];
                        $correct_count++;
                    }
                }

                $results[] = $result;
            }

            // 计算总页数
            $total_pages = ceil($total / $limit);

            exit(json_encode(array(
                'code' => 1,
                'msg' => '检查完成',
                'data' => array(
                    'total_albums' => $total,
                    'current_page' => $page,
                    'total_pages' => $total_pages,
                    'per_page' => $limit,
                    'has_next' => $page < $total_pages,
                    'next_page' => $page < $total_pages ? $page + 1 : null,
                    'statistics' => array(
                        'fixed' => $fixed_count,
                        'correct' => $correct_count,
                        'empty' => $empty_count,
                        'error' => $error_count
                    ),
                    'albums' => $results
                )
            ), JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT));

        } catch (Exception $e) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => '系统错误：' . $e->getMessage()
            )));
        }
    }
    
    /**
     * 单张图片上传（支持按文件名升序逐张上传）
     * 请求方式：POST multipart/form-data
     * 参数：
     *   - album_id: 相册ID（0或不传则创建新相册）
     *   - aid: 自定义相册ID（创建新相册时使用，覆盖album_id）
     *   - album: 相册名称（创建新相册时必填）
     *   - desc: 相册描述
     *   - tags: 标签
     *   - cate_id: 分类ID
     *   - sort_order: 排序序号（用于按文件名升序排序）
     *   - image: 单张图片文件
     * 返回：JSON
     */
    public function upload_single()
    {
        header('Content-Type: application/json; charset=utf-8');
        
        $album_id = isset($_POST['album_id']) ? intval($_POST['album_id']) : 0;
        $album_name = isset($_POST['album']) ? trim($_POST['album']) : '';
        $desc = isset($_POST['desc']) ? trim($_POST['desc']) : '';
        $tags = isset($_POST['tags']) ? trim($_POST['tags']) : '';
        $cate_id = isset($_POST['cate_id']) ? intval($_POST['cate_id']) : 0;
        $sort_order = isset($_POST['sort_order']) ? intval($_POST['sort_order']) : 0;
        $custom_aid = isset($_POST['aid']) ? intval($_POST['aid']) : 0;
        
        // 如果没有上传文件
        if(empty($_FILES['image']) || $_FILES['image']['error'] != 0)
        {
            exit(json_encode(array(
                'code' => 0,
                'msg' => '没有上传图片或上传失败',
                'error' => $_FILES['image']['error'] ?? 'no file'
            )));
        }
        
        // 创建新相册（支持自定义AID）
        if($album_id <= 0)
        {
            if(!$album_name)
            {
                exit(json_encode(array('code' => 0, 'msg' => 'album_name empty')));
            }
            
            if($custom_aid > 0)
            {
                // 检查该aid是否已存在（包括已删除的）
                $check = $this->mdl_album->get_info($custom_aid);
                if($check)
                {
                    if($check['deleted'] == 0)
                    {
                        exit(json_encode(array(
                            'code' => 0,
                            'msg' => 'aid已存在，无法创建新相册: ' . $custom_aid
                        )));
                    }
                    else
                    {
                        exit(json_encode(array(
                            'code' => 0,
                            'msg' => 'aid已存在（已删除状态），无法创建新相册: ' . $custom_aid
                        )));
                    }
                }
                
                // 使用自定义AID直接插入
                $album_data = array(
                    'id' => $custom_aid,
                    'name' => $album_name,
                    'desc' => $desc,
                    'tags' => $tags,
                    'create_time' => time(),
                    'up_time' => time(),
                    'enable_comment' => 1,
                    'cate_id' => $cate_id
                );
                
                $this->mdl_album->db->insert('#@albums', $album_data);
                $album_id = $custom_aid;
                
                if(!$this->mdl_album->db->query())
                {
                    exit(json_encode(array(
                        'code' => 0,
                        'msg' => '创建相册失败: ' . ($this->mdl_album->db->lasterr ?? '未知错误')
                    )));
                }
            }
            else
            {
                $album_data = array(
                    'name' => $album_name,
                    'desc' => $desc,
                    'tags' => $tags,
                    'create_time' => time(),
                    'up_time' => time(),
                    'enable_comment' => 1,
                    'cate_id' => $cate_id
                );
                
                $album_id = $this->mdl_album->save($album_data);
            }
            
            if(!$album_id)
            {
                exit(json_encode(array('code' => 0, 'msg' => 'album create fail')));
            }
            
            // 保存标签（忽略重复插入错误）
            if($tags)
            {
                try {
                    $tag_mdl = &loader::model('tag');
                    $tag_mdl->save_tags($album_id, $tags, 1);
                } catch(Exception $e) {
                    // 忽略标签重复插入错误
                }
            }
        }
        
        // 处理单张图片上传
        $tmp = $_FILES['image']['tmp_name'];
        $filename = $_FILES['image']['name'];
        $filename = preg_replace('/[^\w\-\.\x{4e00}-\x{9fa5}]/u', '_', $filename);
        
        $dir = ROOTDIR . 'uploads/' . date('Ym') . '/';
        if(!is_dir($dir))
        {
            mkdir($dir, 0777, true);
        }
        
        $filepath = $dir . $filename;
        
        // 如果文件已存在，添加时间戳
        if(file_exists($filepath))
        {
            $info = pathinfo($filename);
            $filename = $info['filename'] . '_' . time() . '.' . ($info['extension'] ?? 'jpg');
            $filepath = $dir . $filename;
        }
        
        if(move_uploaded_file($tmp, $filepath))
        {
            $url = '/uploads/' . date('Ym') . '/' . $filename;
            
            // 保存图片信息
            if(method_exists($this->mdl_photo, 'save_upload'))
            {
                $photo_id = $this->mdl_photo->save_upload($album_id, $filepath, $filename);
            }
            else
            {
                $photo_data = array(
                    'album_id' => $album_id,
                    'name' => $filename,
                    'path' => $url,
                    'create_time' => time()
                );
                $photo_id = $this->mdl_photo->save($photo_data);
            }
            
            // 更新相册分类
            if($cate_id > 0)
            {
                $this->mdl_album->update($album_id, array('cate_id' => $cate_id));
                $this->mdl_photo->update_by_aid($album_id, array('cate_id' => $cate_id));
            }
            
            // 更新图片数量
            if(method_exists($this->mdl_album, 'update_photos_num'))
            {
                $this->mdl_album->update_photos_num($album_id);
            }
            
            // 获取当前相册图片数量
            $actual_photos_num = 0;
            if($this->mdl_photo && $this->mdl_photo->db) {
                $this->mdl_photo->db->select(
                    '#@photos', 
                    'COUNT(*) as total', 
                    'album_id = ' . intval($album_id) . ' AND deleted = 0'
                );
                $photo_result = $this->mdl_photo->db->getRow();
                $actual_photos_num = $photo_result ? intval($photo_result['total']) : 0;
            }
            
            exit(json_encode(array(
                'code' => 1,
                'msg' => 'upload success',
                'album_id' => $album_id,
                'photo_id' => $photo_id,
                'filename' => $filename,
                'sort_order' => $sort_order,
                'photos_num' => $actual_photos_num
            )));
        }
        else
        {
            exit(json_encode(array(
                'code' => 0,
                'msg' => 'move_uploaded_file fail',
                'filename' => $filename
            )));
        }
    }
    
    /**
     * 查询已上传的图片数量
     */
    public function get_album_photos()
    {
        header('Content-Type: application/json; charset=utf-8');
        
        $album_id = isset($_GET['album_id']) ? intval($_GET['album_id']) : 0;
        
        if($album_id <= 0) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => 'album_id 不能为空'
            )));
        }
        
        try {
            $this->mdl_photo->db->select(
                '#@photos',
                'COUNT(*) as total',
                'album_id = ' . $album_id . ' AND deleted = 0'
            );
            $result = $this->mdl_photo->db->getRow();
            $photos_num = $result ? intval($result['total']) : 0;
            
            exit(json_encode(array(
                'code' => 1,
                'msg' => 'success',
                'album_id' => $album_id,
                'photos_num' => $photos_num
            )));
        } catch (Exception $e) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => '系统错误：' . $e->getMessage()
            )));
        }
    }
    
    /**
     * 删除问题相册（count_match=0时可删除，=1时不可删除）
     */
    public function delete_album()
    {
        header('Content-Type: application/json; charset=utf-8');
        
        $album_id = isset($_GET['album_id']) ? intval($_GET['album_id']) : 0;
        $count_match = isset($_GET['count_match']) ? intval($_GET['count_match']) : -1;
        
        if($album_id <= 0) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => 'album_id 不能为空'
            )));
        }
        
        if($count_match == -1) {
            $actual_photos_num = 0;
            $upload_count = 0;
            if($this->mdl_photo && $this->mdl_photo->db) {
                $this->mdl_photo->db->select(
                    '#@photos', 
                    'COUNT(*) as total', 
                    'album_id = ' . $album_id . ' AND deleted = 0'
                );
                $photo_result = $this->mdl_photo->db->getRow();
                $actual_photos_num = $photo_result ? intval($photo_result['total']) : 0;
            }
            if($this->mdl_album) {
                $album_info = $this->mdl_album->get_info($album_id);
                $upload_count = $album_info ? intval($album_info['photos_num']) : 0;
            }
            $count_match = ($upload_count > 0 && $actual_photos_num == $upload_count) ? 1 : 0;
        }
        
        if($count_match == 1) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => '上传数量与入库数量一致，不可删除',
                'album_id' => $album_id,
                'count_match' => 1
            )));
        }
        
        try {
            if($this->mdl_album) {
                $result = $this->mdl_album->delete($album_id);
                
                if($result) {
                    exit(json_encode(array(
                        'code' => 1,
                        'msg' => '删除成功',
                        'album_id' => $album_id,
                        'count_match' => 0
                    )));
                } else {
                    exit(json_encode(array(
                        'code' => 0,
                        'msg' => '删除失败',
                        'album_id' => $album_id,
                        'count_match' => 0
                    )));
                }
            } else {
                exit(json_encode(array(
                    'code' => 0,
                    'msg' => '模型不存在'
                )));
            }
        } catch (Exception $e) {
            exit(json_encode(array(
                'code' => 0,
                'msg' => '系统错误：' . $e->getMessage()
            )));
        }
    }
}