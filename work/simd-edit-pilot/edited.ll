; ModuleID = 'edited.cpp'
source_filename = "edited.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@.str = private unnamed_addr constant [24 x i8] c"width > 2 && height > 2\00", align 1
@.str.1 = private unnamed_addr constant [11 x i8] c"edited.cpp\00", align 1
@__PRETTY_FUNCTION__._ZN4Simd4Base20AbsDifferenceSums3x3EPKhmS2_mmmPm = private unnamed_addr constant [116 x i8] c"void Simd::Base::AbsDifferenceSums3x3(const uint8_t *, size_t, const uint8_t *, size_t, size_t, size_t, uint64_t *)\00", align 1
@__PRETTY_FUNCTION__._ZN4Simd4Base26AbsDifferenceSums3x3MaskedEPKhmS2_mS2_mhmmPm = private unnamed_addr constant [156 x i8] c"void Simd::Base::AbsDifferenceSums3x3Masked(const uint8_t *, size_t, const uint8_t *, size_t, const uint8_t *, size_t, uint8_t, size_t, size_t, uint64_t *)\00", align 1

; Function Attrs: mustprogress uwtable
define dso_local void @_ZN4Simd4Base16AbsDifferenceSumEPKhmS2_mmmPm(i8* nocapture noundef readonly %0, i64 noundef %1, i8* nocapture noundef readonly %2, i64 noundef %3, i64 noundef %4, i64 noundef %5, i64* nocapture noundef %6) local_unnamed_addr #0 !dbg !9 {
  store i64 0, i64* %6, align 8, !dbg !12, !tbaa !13
  %8 = icmp eq i64 %5, 0, !dbg !17
  %9 = icmp eq i64 %4, 0
  %10 = or i1 %8, %9, !dbg !18
  br i1 %10, label %36, label %11, !dbg !18

11:                                               ; preds = %7, %28
  %12 = phi i64 [ %34, %28 ], [ 0, %7 ]
  %13 = phi i8* [ %32, %28 ], [ %0, %7 ]
  %14 = phi i8* [ %33, %28 ], [ %2, %7 ]
  br label %15, !dbg !19

15:                                               ; preds = %11, %15
  %16 = phi i64 [ 0, %11 ], [ %26, %15 ]
  %17 = phi i32 [ 0, %11 ], [ %25, %15 ]
  %18 = getelementptr inbounds i8, i8* %13, i64 %16, !dbg !20
  %19 = load i8, i8* %18, align 1, !dbg !20, !tbaa !21
  %20 = zext i8 %19 to i32, !dbg !20
  %21 = getelementptr inbounds i8, i8* %14, i64 %16, !dbg !22
  %22 = load i8, i8* %21, align 1, !dbg !22, !tbaa !21
  %23 = zext i8 %22 to i32, !dbg !22
  %24 = tail call noundef i32 @_ZN4Simd4Base15PixelDifferenceEii(i32 noundef %20, i32 noundef %23), !dbg !23
  %25 = add nsw i32 %24, %17, !dbg !24
  %26 = add nuw i64 %16, 1, !dbg !25
  %27 = icmp eq i64 %26, %4, !dbg !26
  br i1 %27, label %28, label %15, !dbg !19, !llvm.loop !27

28:                                               ; preds = %15
  %29 = sext i32 %25 to i64, !dbg !30
  %30 = load i64, i64* %6, align 8, !dbg !31, !tbaa !13
  %31 = add i64 %30, %29, !dbg !31
  store i64 %31, i64* %6, align 8, !dbg !31, !tbaa !13
  %32 = getelementptr inbounds i8, i8* %13, i64 %1, !dbg !32
  %33 = getelementptr inbounds i8, i8* %14, i64 %3, !dbg !33
  %34 = add nuw i64 %12, 1, !dbg !34
  %35 = icmp eq i64 %34, %5, !dbg !17
  br i1 %35, label %36, label %11, !dbg !18, !llvm.loop !35

36:                                               ; preds = %28, %7
  ret void, !dbg !37
}

declare !dbg !38 noundef i32 @_ZN4Simd4Base15PixelDifferenceEii(i32 noundef, i32 noundef) local_unnamed_addr #1

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local void @_ZN4Simd4Base22AbsDifferenceSumMaskedEPKhmS2_mS2_mhmmPm(i8* nocapture noundef readonly %0, i64 noundef %1, i8* nocapture noundef readonly %2, i64 noundef %3, i8* nocapture noundef readonly %4, i64 noundef %5, i8 noundef zeroext %6, i64 noundef %7, i64 noundef %8, i64* nocapture noundef %9) local_unnamed_addr #2 !dbg !39 {
  store i64 0, i64* %9, align 8, !dbg !40, !tbaa !13
  %11 = icmp eq i64 %8, 0, !dbg !41
  %12 = icmp eq i64 %7, 0
  %13 = or i1 %11, %12, !dbg !42
  br i1 %13, label %53, label %14, !dbg !42

14:                                               ; preds = %10, %45
  %15 = phi i64 [ %47, %45 ], [ 0, %10 ]
  %16 = phi i64 [ %51, %45 ], [ 0, %10 ]
  %17 = phi i8* [ %48, %45 ], [ %0, %10 ]
  %18 = phi i8* [ %49, %45 ], [ %2, %10 ]
  %19 = phi i8* [ %50, %45 ], [ %4, %10 ]
  br label %20, !dbg !43

20:                                               ; preds = %14, %41
  %21 = phi i64 [ 0, %14 ], [ %43, %41 ]
  %22 = phi i32 [ 0, %14 ], [ %42, %41 ]
  %23 = getelementptr inbounds i8, i8* %19, i64 %21, !dbg !44
  %24 = load i8, i8* %23, align 1, !dbg !44, !tbaa !21
  %25 = icmp eq i8 %24, %6, !dbg !45
  br i1 %25, label %26, label %41, !dbg !44

26:                                               ; preds = %20
  %27 = getelementptr inbounds i8, i8* %17, i64 %21, !dbg !46
  %28 = load i8, i8* %27, align 1, !dbg !46, !tbaa !21
  %29 = zext i8 %28 to i32, !dbg !46
  %30 = getelementptr inbounds i8, i8* %18, i64 %21, !dbg !47
  %31 = load i8, i8* %30, align 1, !dbg !47, !tbaa !21
  %32 = zext i8 %31 to i32, !dbg !47
  %33 = sub nsw i32 %29, %32, !dbg !48
  %34 = ashr i32 %33, 8, !dbg !52
  %35 = xor i32 %34, -1, !dbg !53
  %36 = and i32 %33, %35, !dbg !54
  %37 = sub nsw i32 0, %33, !dbg !55
  %38 = and i32 %34, %37, !dbg !56
  %39 = add i32 %38, %22, !dbg !57
  %40 = add i32 %39, %36, !dbg !58
  br label %41, !dbg !59

41:                                               ; preds = %26, %20
  %42 = phi i32 [ %40, %26 ], [ %22, %20 ], !dbg !60
  %43 = add nuw i64 %21, 1, !dbg !61
  %44 = icmp eq i64 %43, %7, !dbg !62
  br i1 %44, label %45, label %20, !dbg !43, !llvm.loop !63

45:                                               ; preds = %41
  %46 = sext i32 %42 to i64, !dbg !65
  %47 = add i64 %15, %46, !dbg !66
  store i64 %47, i64* %9, align 8, !dbg !66, !tbaa !13
  %48 = getelementptr inbounds i8, i8* %17, i64 %1, !dbg !67
  %49 = getelementptr inbounds i8, i8* %18, i64 %3, !dbg !68
  %50 = getelementptr inbounds i8, i8* %19, i64 %5, !dbg !69
  %51 = add nuw i64 %16, 1, !dbg !70
  %52 = icmp eq i64 %51, %8, !dbg !41
  br i1 %52, label %53, label %14, !dbg !42, !llvm.loop !71

53:                                               ; preds = %45, %10
  ret void, !dbg !73
}

; Function Attrs: mustprogress nounwind uwtable
define dso_local void @_ZN4Simd4Base20AbsDifferenceSums3x3EPKhmS2_mmmPm(i8* nocapture noundef readonly %0, i64 noundef %1, i8* nocapture noundef readonly %2, i64 noundef %3, i64 noundef %4, i64 noundef %5, i64* nocapture noundef %6) local_unnamed_addr #3 !dbg !74 {
  %8 = icmp ugt i64 %4, 2, !dbg !75
  %9 = icmp ugt i64 %5, 2, !dbg !75
  %10 = and i1 %8, %9, !dbg !75
  br i1 %10, label %12, label %11, !dbg !75

11:                                               ; preds = %7
  tail call void @__assert_fail(i8* noundef getelementptr inbounds ([24 x i8], [24 x i8]* @.str, i64 0, i64 0), i8* noundef getelementptr inbounds ([11 x i8], [11 x i8]* @.str.1, i64 0, i64 0), i32 noundef 70, i8* noundef getelementptr inbounds ([116 x i8], [116 x i8]* @__PRETTY_FUNCTION__._ZN4Simd4Base20AbsDifferenceSums3x3EPKhmS2_mmmPm, i64 0, i64 0)) #6, !dbg !75
  unreachable, !dbg !75

12:                                               ; preds = %7
  %13 = bitcast i64* %6 to i8*
  call void @llvm.memset.p0i8.i64(i8* noundef nonnull align 8 dereferenceable(72) %13, i8 0, i64 72, i1 false), !dbg !76, !tbaa !13
  %14 = add i64 %5, -2, !dbg !77
  %15 = add i64 %4, -2, !dbg !78
  %16 = add i64 %1, 1, !dbg !79
  %17 = getelementptr inbounds i8, i8* %0, i64 %16, !dbg !80
  %18 = add i64 %3, 1, !dbg !81
  %19 = getelementptr inbounds i8, i8* %2, i64 %18, !dbg !82
  %20 = getelementptr inbounds i64, i64* %6, i64 4
  %21 = getelementptr inbounds i64, i64* %6, i64 8
  %22 = bitcast i64* %6 to <4 x i64>*
  %23 = bitcast i64* %6 to <4 x i64>*
  %24 = bitcast i64* %20 to <4 x i64>*
  %25 = bitcast i64* %20 to <4 x i64>*
  br label %26, !dbg !83

26:                                               ; preds = %12, %99
  %27 = phi i8* [ %109, %99 ], [ %17, %12 ]
  %28 = phi i64 [ %111, %99 ], [ 0, %12 ]
  %29 = phi i8* [ %110, %99 ], [ %19, %12 ]
  %30 = getelementptr inbounds i8, i8* %29, i64 -1
  %31 = load i8, i8* %30, align 1, !dbg !84, !tbaa !21
  %32 = load i8, i8* %29, align 1, !dbg !85, !tbaa !21
  br label %33, !dbg !86

33:                                               ; preds = %26, %33
  %34 = phi i8 [ %32, %26 ], [ %67, %33 ], !dbg !85
  %35 = phi i8 [ %31, %26 ], [ %34, %33 ], !dbg !84
  %36 = phi i32 [ 0, %26 ], [ %97, %33 ], !dbg !87
  %37 = phi i64 [ 0, %26 ], [ %65, %33 ]
  %38 = phi <4 x i32> [ zeroinitializer, %26 ], [ %64, %33 ], !dbg !87
  %39 = phi <4 x i32> [ zeroinitializer, %26 ], [ %85, %33 ], !dbg !87
  %40 = getelementptr inbounds i8, i8* %27, i64 %37, !dbg !87
  %41 = load i8, i8* %40, align 1, !dbg !87, !tbaa !21
  %42 = zext i8 %41 to i32, !dbg !87
  %43 = sub i64 %37, %3, !dbg !88
  %44 = add i64 %43, -1, !dbg !89
  %45 = getelementptr inbounds i8, i8* %29, i64 %44, !dbg !90
  %46 = load i8, i8* %45, align 1, !dbg !90, !tbaa !21
  %47 = getelementptr inbounds i8, i8* %29, i64 %43, !dbg !91
  %48 = bitcast i8* %47 to <2 x i8>*, !dbg !91
  %49 = load <2 x i8>, <2 x i8>* %48, align 1, !dbg !91, !tbaa !21
  %50 = insertelement <4 x i8> poison, i8 %46, i64 0, !dbg !90
  %51 = shufflevector <2 x i8> %49, <2 x i8> poison, <4 x i32> <i32 0, i32 1, i32 undef, i32 undef>, !dbg !90
  %52 = shufflevector <4 x i8> %50, <4 x i8> %51, <4 x i32> <i32 0, i32 4, i32 5, i32 undef>, !dbg !90
  %53 = insertelement <4 x i8> %52, i8 %35, i64 3, !dbg !90
  %54 = zext <4 x i8> %53 to <4 x i32>, !dbg !90
  %55 = insertelement <4 x i32> poison, i32 %42, i64 0, !dbg !92
  %56 = shufflevector <4 x i32> %55, <4 x i32> poison, <4 x i32> zeroinitializer, !dbg !92
  %57 = sub nsw <4 x i32> %56, %54, !dbg !92
  %58 = ashr <4 x i32> %57, <i32 8, i32 8, i32 8, i32 8>, !dbg !94
  %59 = xor <4 x i32> %58, <i32 -1, i32 -1, i32 -1, i32 -1>, !dbg !95
  %60 = and <4 x i32> %57, %59, !dbg !96
  %61 = sub nsw <4 x i32> zeroinitializer, %57, !dbg !97
  %62 = and <4 x i32> %58, %61, !dbg !98
  %63 = add <4 x i32> %62, %38, !dbg !99
  %64 = add <4 x i32> %63, %60, !dbg !100
  %65 = add nuw i64 %37, 1, !dbg !101
  %66 = getelementptr inbounds i8, i8* %29, i64 %65, !dbg !102
  %67 = load i8, i8* %66, align 1, !dbg !102, !tbaa !21
  %68 = add i64 %37, %3, !dbg !103
  %69 = add i64 %68, -1, !dbg !104
  %70 = getelementptr inbounds i8, i8* %29, i64 %69, !dbg !105
  %71 = bitcast i8* %70 to <2 x i8>*, !dbg !105
  %72 = load <2 x i8>, <2 x i8>* %71, align 1, !dbg !105, !tbaa !21
  %73 = insertelement <4 x i8> poison, i8 %34, i64 0, !dbg !85
  %74 = insertelement <4 x i8> %73, i8 %67, i64 1, !dbg !85
  %75 = shufflevector <2 x i8> %72, <2 x i8> poison, <4 x i32> <i32 0, i32 1, i32 undef, i32 undef>, !dbg !85
  %76 = shufflevector <4 x i8> %74, <4 x i8> %75, <4 x i32> <i32 0, i32 1, i32 4, i32 5>, !dbg !85
  %77 = zext <4 x i8> %76 to <4 x i32>, !dbg !85
  %78 = sub nsw <4 x i32> %56, %77, !dbg !106
  %79 = ashr <4 x i32> %78, <i32 8, i32 8, i32 8, i32 8>, !dbg !108
  %80 = xor <4 x i32> %79, <i32 -1, i32 -1, i32 -1, i32 -1>, !dbg !109
  %81 = and <4 x i32> %78, %80, !dbg !110
  %82 = sub nsw <4 x i32> zeroinitializer, %78, !dbg !111
  %83 = and <4 x i32> %79, %82, !dbg !112
  %84 = add <4 x i32> %83, %39, !dbg !113
  %85 = add <4 x i32> %84, %81, !dbg !114
  %86 = add i64 %68, 1, !dbg !115
  %87 = getelementptr inbounds i8, i8* %29, i64 %86, !dbg !116
  %88 = load i8, i8* %87, align 1, !dbg !116, !tbaa !21
  %89 = zext i8 %88 to i32, !dbg !116
  %90 = sub nsw i32 %42, %89, !dbg !117
  %91 = ashr i32 %90, 8, !dbg !119
  %92 = xor i32 %91, -1, !dbg !120
  %93 = and i32 %90, %92, !dbg !121
  %94 = sub nsw i32 0, %90, !dbg !122
  %95 = and i32 %91, %94, !dbg !123
  %96 = add i32 %95, %36, !dbg !124
  %97 = add i32 %96, %93, !dbg !125
  %98 = icmp eq i64 %65, %15, !dbg !126
  br i1 %98, label %99, label %33, !dbg !86, !llvm.loop !127

99:                                               ; preds = %33
  %100 = sext <4 x i32> %64 to <4 x i64>, !dbg !129
  %101 = load <4 x i64>, <4 x i64>* %22, align 8, !dbg !130, !tbaa !13
  %102 = add <4 x i64> %101, %100, !dbg !130
  store <4 x i64> %102, <4 x i64>* %23, align 8, !dbg !130, !tbaa !13
  %103 = sext <4 x i32> %85 to <4 x i64>, !dbg !129
  %104 = load <4 x i64>, <4 x i64>* %24, align 8, !dbg !130, !tbaa !13
  %105 = add <4 x i64> %104, %103, !dbg !130
  store <4 x i64> %105, <4 x i64>* %25, align 8, !dbg !130, !tbaa !13
  %106 = sext i32 %97 to i64, !dbg !129
  %107 = load i64, i64* %21, align 8, !dbg !130, !tbaa !13
  %108 = add i64 %107, %106, !dbg !130
  store i64 %108, i64* %21, align 8, !dbg !130, !tbaa !13
  %109 = getelementptr inbounds i8, i8* %27, i64 %1, !dbg !131
  %110 = getelementptr inbounds i8, i8* %29, i64 %3, !dbg !132
  %111 = add nuw i64 %28, 1, !dbg !133
  %112 = icmp eq i64 %111, %14, !dbg !134
  br i1 %112, label %113, label %26, !dbg !83, !llvm.loop !135

113:                                              ; preds = %99
  ret void, !dbg !137
}

; Function Attrs: noreturn nounwind
declare void @__assert_fail(i8* noundef, i8* noundef, i32 noundef, i8* noundef) local_unnamed_addr #4

; Function Attrs: mustprogress nounwind uwtable
define dso_local void @_ZN4Simd4Base26AbsDifferenceSums3x3MaskedEPKhmS2_mS2_mhmmPm(i8* nocapture noundef readonly %0, i64 noundef %1, i8* nocapture noundef readonly %2, i64 noundef %3, i8* nocapture noundef readonly %4, i64 noundef %5, i8 noundef zeroext %6, i64 noundef %7, i64 noundef %8, i64* nocapture noundef %9) local_unnamed_addr #3 !dbg !138 {
  %11 = icmp ugt i64 %7, 2, !dbg !139
  %12 = icmp ugt i64 %8, 2, !dbg !139
  %13 = and i1 %11, %12, !dbg !139
  br i1 %13, label %15, label %14, !dbg !139

14:                                               ; preds = %10
  tail call void @__assert_fail(i8* noundef getelementptr inbounds ([24 x i8], [24 x i8]* @.str, i64 0, i64 0), i8* noundef getelementptr inbounds ([11 x i8], [11 x i8]* @.str.1, i64 0, i64 0), i32 noundef 110, i8* noundef getelementptr inbounds ([156 x i8], [156 x i8]* @__PRETTY_FUNCTION__._ZN4Simd4Base26AbsDifferenceSums3x3MaskedEPKhmS2_mS2_mhmmPm, i64 0, i64 0)) #6, !dbg !139
  unreachable, !dbg !139

15:                                               ; preds = %10
  %16 = bitcast i64* %9 to i8*
  call void @llvm.memset.p0i8.i64(i8* noundef nonnull align 8 dereferenceable(72) %16, i8 0, i64 72, i1 false), !dbg !140, !tbaa !13
  %17 = add i64 %8, -2, !dbg !141
  %18 = add i64 %7, -2, !dbg !142
  %19 = add i64 %1, 1, !dbg !143
  %20 = getelementptr inbounds i8, i8* %0, i64 %19, !dbg !144
  %21 = add i64 %3, 1, !dbg !145
  %22 = getelementptr inbounds i8, i8* %2, i64 %21, !dbg !146
  %23 = add i64 %5, 1, !dbg !147
  %24 = getelementptr inbounds i8, i8* %4, i64 %23, !dbg !148
  %25 = getelementptr inbounds i64, i64* %9, i64 4
  %26 = getelementptr inbounds i64, i64* %9, i64 8
  %27 = bitcast i64* %9 to <4 x i64>*
  %28 = bitcast i64* %9 to <4 x i64>*
  %29 = bitcast i64* %25 to <4 x i64>*
  %30 = bitcast i64* %25 to <4 x i64>*
  br label %31, !dbg !149

31:                                               ; preds = %15, %109
  %32 = phi i8* [ %119, %109 ], [ %20, %15 ]
  %33 = phi i64 [ %122, %109 ], [ 0, %15 ]
  %34 = phi i8* [ %120, %109 ], [ %22, %15 ]
  %35 = phi i8* [ %121, %109 ], [ %24, %15 ]
  br label %36, !dbg !150

36:                                               ; preds = %31, %103
  %37 = phi i32 [ 0, %31 ], [ %104, %103 ]
  %38 = phi i64 [ 0, %31 ], [ %107, %103 ]
  %39 = phi <4 x i32> [ zeroinitializer, %31 ], [ %105, %103 ]
  %40 = phi <4 x i32> [ zeroinitializer, %31 ], [ %106, %103 ]
  %41 = getelementptr inbounds i8, i8* %35, i64 %38, !dbg !151
  %42 = load i8, i8* %41, align 1, !dbg !151, !tbaa !21
  %43 = icmp eq i8 %42, %6, !dbg !152
  br i1 %43, label %44, label %103, !dbg !151

44:                                               ; preds = %36
  %45 = getelementptr inbounds i8, i8* %32, i64 %38, !dbg !153
  %46 = load i8, i8* %45, align 1, !dbg !153, !tbaa !21
  %47 = zext i8 %46 to i32, !dbg !153
  %48 = sub i64 %38, %3, !dbg !154
  %49 = add i64 %48, -1, !dbg !155
  %50 = getelementptr inbounds i8, i8* %34, i64 %49, !dbg !156
  %51 = load i8, i8* %50, align 1, !dbg !156, !tbaa !21
  %52 = getelementptr inbounds i8, i8* %34, i64 %48, !dbg !157
  %53 = bitcast i8* %52 to <2 x i8>*, !dbg !157
  %54 = load <2 x i8>, <2 x i8>* %53, align 1, !dbg !157, !tbaa !21
  %55 = add i64 %38, -1, !dbg !158
  %56 = getelementptr inbounds i8, i8* %34, i64 %55, !dbg !159
  %57 = load i8, i8* %56, align 1, !dbg !159, !tbaa !21
  %58 = insertelement <4 x i8> poison, i8 %51, i64 0, !dbg !156
  %59 = shufflevector <2 x i8> %54, <2 x i8> poison, <4 x i32> <i32 0, i32 1, i32 undef, i32 undef>, !dbg !156
  %60 = shufflevector <4 x i8> %58, <4 x i8> %59, <4 x i32> <i32 0, i32 4, i32 5, i32 undef>, !dbg !156
  %61 = insertelement <4 x i8> %60, i8 %57, i64 3, !dbg !156
  %62 = zext <4 x i8> %61 to <4 x i32>, !dbg !156
  %63 = insertelement <4 x i32> poison, i32 %47, i64 0, !dbg !160
  %64 = shufflevector <4 x i32> %63, <4 x i32> poison, <4 x i32> zeroinitializer, !dbg !160
  %65 = sub nsw <4 x i32> %64, %62, !dbg !160
  %66 = ashr <4 x i32> %65, <i32 8, i32 8, i32 8, i32 8>, !dbg !162
  %67 = xor <4 x i32> %66, <i32 -1, i32 -1, i32 -1, i32 -1>, !dbg !163
  %68 = and <4 x i32> %65, %67, !dbg !164
  %69 = sub nsw <4 x i32> zeroinitializer, %65, !dbg !165
  %70 = and <4 x i32> %66, %69, !dbg !166
  %71 = add <4 x i32> %70, %39, !dbg !167
  %72 = add <4 x i32> %71, %68, !dbg !168
  %73 = getelementptr inbounds i8, i8* %34, i64 %38, !dbg !169
  %74 = bitcast i8* %73 to <2 x i8>*, !dbg !169
  %75 = load <2 x i8>, <2 x i8>* %74, align 1, !dbg !169, !tbaa !21
  %76 = add i64 %38, %3, !dbg !170
  %77 = add i64 %76, -1, !dbg !171
  %78 = getelementptr inbounds i8, i8* %34, i64 %77, !dbg !172
  %79 = bitcast i8* %78 to <2 x i8>*, !dbg !172
  %80 = load <2 x i8>, <2 x i8>* %79, align 1, !dbg !172, !tbaa !21
  %81 = shufflevector <2 x i8> %75, <2 x i8> %80, <4 x i32> <i32 0, i32 1, i32 2, i32 3>, !dbg !169
  %82 = zext <4 x i8> %81 to <4 x i32>, !dbg !169
  %83 = sub nsw <4 x i32> %64, %82, !dbg !173
  %84 = ashr <4 x i32> %83, <i32 8, i32 8, i32 8, i32 8>, !dbg !175
  %85 = xor <4 x i32> %84, <i32 -1, i32 -1, i32 -1, i32 -1>, !dbg !176
  %86 = and <4 x i32> %83, %85, !dbg !177
  %87 = sub nsw <4 x i32> zeroinitializer, %83, !dbg !178
  %88 = and <4 x i32> %84, %87, !dbg !179
  %89 = add <4 x i32> %88, %40, !dbg !180
  %90 = add <4 x i32> %89, %86, !dbg !181
  %91 = add i64 %76, 1, !dbg !182
  %92 = getelementptr inbounds i8, i8* %34, i64 %91, !dbg !183
  %93 = load i8, i8* %92, align 1, !dbg !183, !tbaa !21
  %94 = zext i8 %93 to i32, !dbg !183
  %95 = sub nsw i32 %47, %94, !dbg !184
  %96 = ashr i32 %95, 8, !dbg !186
  %97 = xor i32 %96, -1, !dbg !187
  %98 = and i32 %95, %97, !dbg !188
  %99 = sub nsw i32 0, %95, !dbg !189
  %100 = and i32 %96, %99, !dbg !190
  %101 = add i32 %100, %37, !dbg !191
  %102 = add i32 %101, %98, !dbg !192
  br label %103, !dbg !193

103:                                              ; preds = %36, %44
  %104 = phi i32 [ %102, %44 ], [ %37, %36 ]
  %105 = phi <4 x i32> [ %72, %44 ], [ %39, %36 ]
  %106 = phi <4 x i32> [ %90, %44 ], [ %40, %36 ]
  %107 = add nuw i64 %38, 1, !dbg !194
  %108 = icmp eq i64 %107, %18, !dbg !195
  br i1 %108, label %109, label %36, !dbg !150, !llvm.loop !196

109:                                              ; preds = %103
  %110 = sext <4 x i32> %105 to <4 x i64>, !dbg !198
  %111 = load <4 x i64>, <4 x i64>* %27, align 8, !dbg !199, !tbaa !13
  %112 = add <4 x i64> %111, %110, !dbg !199
  store <4 x i64> %112, <4 x i64>* %28, align 8, !dbg !199, !tbaa !13
  %113 = sext <4 x i32> %106 to <4 x i64>, !dbg !198
  %114 = load <4 x i64>, <4 x i64>* %29, align 8, !dbg !199, !tbaa !13
  %115 = add <4 x i64> %114, %113, !dbg !199
  store <4 x i64> %115, <4 x i64>* %30, align 8, !dbg !199, !tbaa !13
  %116 = sext i32 %104 to i64, !dbg !198
  %117 = load i64, i64* %26, align 8, !dbg !199, !tbaa !13
  %118 = add i64 %117, %116, !dbg !199
  store i64 %118, i64* %26, align 8, !dbg !199, !tbaa !13
  %119 = getelementptr inbounds i8, i8* %32, i64 %1, !dbg !200
  %120 = getelementptr inbounds i8, i8* %34, i64 %3, !dbg !201
  %121 = getelementptr inbounds i8, i8* %35, i64 %5, !dbg !202
  %122 = add nuw i64 %33, 1, !dbg !203
  %123 = icmp eq i64 %122, %17, !dbg !204
  br i1 %123, label %124, label %31, !dbg !149, !llvm.loop !205

124:                                              ; preds = %109
  ret void, !dbg !207
}

; Function Attrs: argmemonly nofree nounwind willreturn writeonly
declare void @llvm.memset.p0i8.i64(i8* nocapture writeonly, i8, i64, i1 immarg) #5

attributes #0 = { mustprogress uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #1 = { "frame-pointer"="none" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #2 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #3 = { mustprogress nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #4 = { noreturn nounwind "frame-pointer"="none" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #5 = { argmemonly nofree nounwind willreturn writeonly }
attributes #6 = { noreturn nounwind }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "edited.cpp", directory: "/tmp/isac-edit.Cwwv6i", checksumkind: CSK_MD5, checksum: "b159be1b9c29038f56e10e54b3e6e2d8")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "AbsDifferenceSum", scope: !1, file: !1, line: 31, type: !10, scopeLine: 33, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !11)
!10 = !DISubroutineType(types: !11)
!11 = !{}
!12 = !DILocation(line: 34, column: 18, scope: !9)
!13 = !{!14, !14, i64 0}
!14 = !{!"long", !15, i64 0}
!15 = !{!"omnipotent char", !16, i64 0}
!16 = !{!"Simple C++ TBAA"}
!17 = !DILocation(line: 35, column: 38, scope: !9)
!18 = !DILocation(line: 35, column: 13, scope: !9)
!19 = !DILocation(line: 38, column: 17, scope: !9)
!20 = !DILocation(line: 40, column: 47, scope: !9)
!21 = !{!15, !15, i64 0}
!22 = !DILocation(line: 40, column: 55, scope: !9)
!23 = !DILocation(line: 40, column: 31, scope: !9)
!24 = !DILocation(line: 40, column: 28, scope: !9)
!25 = !DILocation(line: 38, column: 51, scope: !9)
!26 = !DILocation(line: 38, column: 42, scope: !9)
!27 = distinct !{!27, !19, !28, !29}
!28 = !DILocation(line: 41, column: 17, scope: !9)
!29 = !{!"llvm.loop.mustprogress"}
!30 = !DILocation(line: 42, column: 25, scope: !9)
!31 = !DILocation(line: 42, column: 22, scope: !9)
!32 = !DILocation(line: 43, column: 19, scope: !9)
!33 = !DILocation(line: 44, column: 19, scope: !9)
!34 = !DILocation(line: 35, column: 48, scope: !9)
!35 = distinct !{!35, !18, !36, !29}
!36 = !DILocation(line: 45, column: 13, scope: !9)
!37 = !DILocation(line: 46, column: 9, scope: !9)
!38 = !DISubprogram(name: "PixelDifference", scope: !1, file: !1, line: 30, type: !10, flags: DIFlagPrototyped, spFlags: DISPFlagOptimized, retainedNodes: !11)
!39 = distinct !DISubprogram(name: "AbsDifferenceSumMasked", scope: !1, file: !1, line: 48, type: !10, scopeLine: 50, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !11)
!40 = !DILocation(line: 51, column: 18, scope: !39)
!41 = !DILocation(line: 52, column: 38, scope: !39)
!42 = !DILocation(line: 52, column: 13, scope: !39)
!43 = !DILocation(line: 55, column: 17, scope: !39)
!44 = !DILocation(line: 57, column: 25, scope: !39)
!45 = !DILocation(line: 57, column: 35, scope: !39)
!46 = !DILocation(line: 58, column: 51, scope: !39)
!47 = !DILocation(line: 58, column: 59, scope: !39)
!48 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !51)
!49 = distinct !DISubprogram(name: "AbsDifferenceU8", scope: !50, file: !50, line: 144, type: !10, scopeLine: 145, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !11)
!50 = !DIFile(filename: "./Simd/SimdMath.h", directory: "/tmp/isac-edit.Cwwv6i", checksumkind: CSK_MD5, checksum: "5fdf7bf0b02cdee063e62d77316ce545")
!51 = distinct !DILocation(line: 58, column: 35, scope: !39)
!52 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !51)
!53 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !51)
!54 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !51)
!55 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !51)
!56 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !51)
!57 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !51)
!58 = !DILocation(line: 58, column: 32, scope: !39)
!59 = !DILocation(line: 58, column: 25, scope: !39)
!60 = !DILocation(line: 0, scope: !39)
!61 = !DILocation(line: 55, column: 51, scope: !39)
!62 = !DILocation(line: 55, column: 42, scope: !39)
!63 = distinct !{!63, !43, !64, !29}
!64 = !DILocation(line: 59, column: 17, scope: !39)
!65 = !DILocation(line: 60, column: 25, scope: !39)
!66 = !DILocation(line: 60, column: 22, scope: !39)
!67 = !DILocation(line: 61, column: 19, scope: !39)
!68 = !DILocation(line: 62, column: 19, scope: !39)
!69 = !DILocation(line: 63, column: 22, scope: !39)
!70 = !DILocation(line: 52, column: 48, scope: !39)
!71 = distinct !{!71, !42, !72, !29}
!72 = !DILocation(line: 64, column: 13, scope: !39)
!73 = !DILocation(line: 65, column: 9, scope: !39)
!74 = distinct !DISubprogram(name: "AbsDifferenceSums3x3", scope: !1, file: !1, line: 67, type: !10, scopeLine: 69, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !11)
!75 = !DILocation(line: 70, column: 13, scope: !74)
!76 = !DILocation(line: 73, column: 25, scope: !74)
!77 = !DILocation(line: 75, column: 20, scope: !74)
!78 = !DILocation(line: 76, column: 19, scope: !74)
!79 = !DILocation(line: 77, column: 26, scope: !74)
!80 = !DILocation(line: 77, column: 21, scope: !74)
!81 = !DILocation(line: 78, column: 29, scope: !74)
!82 = !DILocation(line: 78, column: 24, scope: !74)
!83 = !DILocation(line: 79, column: 13, scope: !74)
!84 = !DILocation(line: 91, column: 58, scope: !74)
!85 = !DILocation(line: 92, column: 58, scope: !74)
!86 = !DILocation(line: 85, column: 17, scope: !74)
!87 = !DILocation(line: 87, column: 33, scope: !74)
!88 = !DILocation(line: 88, column: 73, scope: !74)
!89 = !DILocation(line: 88, column: 92, scope: !74)
!90 = !DILocation(line: 88, column: 58, scope: !74)
!91 = !DILocation(line: 89, column: 58, scope: !74)
!92 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !93)
!93 = distinct !DILocation(line: 88, column: 35, scope: !74)
!94 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !93)
!95 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !93)
!96 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !93)
!97 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !93)
!98 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !93)
!99 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !93)
!100 = !DILocation(line: 88, column: 32, scope: !74)
!101 = !DILocation(line: 93, column: 73, scope: !74)
!102 = !DILocation(line: 93, column: 58, scope: !74)
!103 = !DILocation(line: 94, column: 73, scope: !74)
!104 = !DILocation(line: 94, column: 92, scope: !74)
!105 = !DILocation(line: 94, column: 58, scope: !74)
!106 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !107)
!107 = distinct !DILocation(line: 92, column: 35, scope: !74)
!108 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !107)
!109 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !107)
!110 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !107)
!111 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !107)
!112 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !107)
!113 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !107)
!114 = !DILocation(line: 92, column: 32, scope: !74)
!115 = !DILocation(line: 96, column: 92, scope: !74)
!116 = !DILocation(line: 96, column: 58, scope: !74)
!117 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !118)
!118 = distinct !DILocation(line: 96, column: 35, scope: !74)
!119 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !118)
!120 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !118)
!121 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !118)
!122 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !118)
!123 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !118)
!124 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !118)
!125 = !DILocation(line: 96, column: 32, scope: !74)
!126 = !DILocation(line: 85, column: 42, scope: !74)
!127 = distinct !{!127, !86, !128, !29}
!128 = !DILocation(line: 97, column: 17, scope: !74)
!129 = !DILocation(line: 100, column: 32, scope: !74)
!130 = !DILocation(line: 100, column: 29, scope: !74)
!131 = !DILocation(line: 102, column: 25, scope: !74)
!132 = !DILocation(line: 103, column: 28, scope: !74)
!133 = !DILocation(line: 79, column: 48, scope: !74)
!134 = !DILocation(line: 79, column: 38, scope: !74)
!135 = distinct !{!135, !83, !136, !29}
!136 = !DILocation(line: 104, column: 13, scope: !74)
!137 = !DILocation(line: 105, column: 9, scope: !74)
!138 = distinct !DISubprogram(name: "AbsDifferenceSums3x3Masked", scope: !1, file: !1, line: 107, type: !10, scopeLine: 109, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !11)
!139 = !DILocation(line: 110, column: 13, scope: !138)
!140 = !DILocation(line: 113, column: 25, scope: !138)
!141 = !DILocation(line: 115, column: 20, scope: !138)
!142 = !DILocation(line: 116, column: 19, scope: !138)
!143 = !DILocation(line: 117, column: 26, scope: !138)
!144 = !DILocation(line: 117, column: 21, scope: !138)
!145 = !DILocation(line: 118, column: 29, scope: !138)
!146 = !DILocation(line: 118, column: 24, scope: !138)
!147 = !DILocation(line: 119, column: 23, scope: !138)
!148 = !DILocation(line: 119, column: 18, scope: !138)
!149 = !DILocation(line: 120, column: 13, scope: !138)
!150 = !DILocation(line: 126, column: 17, scope: !138)
!151 = !DILocation(line: 128, column: 25, scope: !138)
!152 = !DILocation(line: 128, column: 35, scope: !138)
!153 = !DILocation(line: 130, column: 37, scope: !138)
!154 = !DILocation(line: 131, column: 77, scope: !138)
!155 = !DILocation(line: 131, column: 96, scope: !138)
!156 = !DILocation(line: 131, column: 62, scope: !138)
!157 = !DILocation(line: 132, column: 62, scope: !138)
!158 = !DILocation(line: 134, column: 77, scope: !138)
!159 = !DILocation(line: 134, column: 62, scope: !138)
!160 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !161)
!161 = distinct !DILocation(line: 131, column: 39, scope: !138)
!162 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !161)
!163 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !161)
!164 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !161)
!165 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !161)
!166 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !161)
!167 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !161)
!168 = !DILocation(line: 131, column: 36, scope: !138)
!169 = !DILocation(line: 135, column: 62, scope: !138)
!170 = !DILocation(line: 137, column: 77, scope: !138)
!171 = !DILocation(line: 137, column: 96, scope: !138)
!172 = !DILocation(line: 137, column: 62, scope: !138)
!173 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !174)
!174 = distinct !DILocation(line: 135, column: 39, scope: !138)
!175 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !174)
!176 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !174)
!177 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !174)
!178 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !174)
!179 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !174)
!180 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !174)
!181 = !DILocation(line: 135, column: 36, scope: !138)
!182 = !DILocation(line: 139, column: 96, scope: !138)
!183 = !DILocation(line: 139, column: 62, scope: !138)
!184 = !DILocation(line: 146, column: 23, scope: !49, inlinedAt: !185)
!185 = distinct !DILocation(line: 139, column: 39, scope: !138)
!186 = !DILocation(line: 147, column: 23, scope: !49, inlinedAt: !185)
!187 = !DILocation(line: 148, column: 25, scope: !49, inlinedAt: !185)
!188 = !DILocation(line: 148, column: 23, scope: !49, inlinedAt: !185)
!189 = !DILocation(line: 148, column: 32, scope: !49, inlinedAt: !185)
!190 = !DILocation(line: 148, column: 35, scope: !49, inlinedAt: !185)
!191 = !DILocation(line: 148, column: 29, scope: !49, inlinedAt: !185)
!192 = !DILocation(line: 139, column: 36, scope: !138)
!193 = !DILocation(line: 140, column: 21, scope: !138)
!194 = !DILocation(line: 126, column: 51, scope: !138)
!195 = !DILocation(line: 126, column: 42, scope: !138)
!196 = distinct !{!196, !150, !197, !29}
!197 = !DILocation(line: 141, column: 17, scope: !138)
!198 = !DILocation(line: 144, column: 32, scope: !138)
!199 = !DILocation(line: 144, column: 29, scope: !138)
!200 = !DILocation(line: 146, column: 25, scope: !138)
!201 = !DILocation(line: 147, column: 28, scope: !138)
!202 = !DILocation(line: 148, column: 22, scope: !138)
!203 = !DILocation(line: 120, column: 48, scope: !138)
!204 = !DILocation(line: 120, column: 38, scope: !138)
!205 = distinct !{!205, !149, !206, !29}
!206 = !DILocation(line: 149, column: 13, scope: !138)
!207 = !DILocation(line: 150, column: 9, scope: !138)
